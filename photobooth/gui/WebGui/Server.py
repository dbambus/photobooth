#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Photobooth - a flexible photo booth software
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.

"""Web server that shows the photobooth in a browser.

Runs in the GUI process instead of the Qt GUI. A browser in kiosk mode
opens http://localhost:<port>/ and talks to it over one WebSocket:

* server -> browser: the current view as JSON text, preview frames as
  binary JPEG messages
* browser -> server: what the guest did, e.g. ``{"action": "trigger"}``
"""

import asyncio
import json
import logging
import os
import threading

from aiohttp import WSMsgType, web

from ...Threading import Workers
from ... import StateMachine
from ..GuiPostprocessor import GuiPostprocessor
from .Flow import Flow

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
FONT_DIR = os.path.join(os.path.dirname(__file__), "..", "Qt5Gui", "fonts")


class Clients:
    """The connected browsers. Normally just the one in kiosk mode."""

    def __init__(self):
        self._sockets = set()
        self._sending_preview = set()

    def add(self, ws):
        self._sockets.add(ws)

    def remove(self, ws):
        self._sockets.discard(ws)
        self._sending_preview.discard(ws)

    def __len__(self):
        return len(self._sockets)

    async def send_view(self, view):
        text = json.dumps(view)
        for ws in list(self._sockets):
            try:
                await ws.send_str(text)
            except ConnectionError:
                self.remove(ws)

    async def send_preview(self, jpeg):
        # A browser that is still busy with the previous frame skips this
        # one instead of letting frames pile up: the preview has to stay
        # current, not complete.
        for ws in list(self._sockets):
            if ws in self._sending_preview:
                continue
            self._sending_preview.add(ws)
            try:
                await ws.send_bytes(jpeg)
            except ConnectionError:
                self.remove(ws)
            finally:
                self._sending_preview.discard(ws)


def sound_files(config):
    """The countdown sounds to serve, as {name: path}; empty if disabled."""
    if not config.getBool("Audio", "enable"):
        return {}

    files = {}
    for name, key in (("beep", "beep_wav"), ("shutter", "shutter_wav")):
        path = os.path.abspath(config.get("Audio", key))
        if os.path.isfile(path):
            files[name] = path
        else:
            logging.warning('WebGui: Sound file "%s" not found', path)
    return files


def make_postprocessor(config):
    """Printing for the web GUI, or None if it is off or cannot work here."""
    if not config.getBool("Printer", "enable"):
        return None

    if config.get("Printer", "module") != "PyCUPS":
        # PrinterPyQt5 paints with Qt, which the web GUI does not run.
        logging.warning(
            'WebGui: Printer module "%s" needs the Qt GUI, use PyCUPS. '
            "Printing is off.",
            config.get("Printer", "module"),
        )
        return None

    try:
        return GuiPostprocessor(config)
    except Exception as e:
        # E.g. CUPS not running - the photobooth itself should still start.
        logging.exception("WebGui: Printing is off, setting it up failed: %s", e)
        return None


def make_app(flow, clients, sounds=None):
    """Create the aiohttp application serving page, picture and WebSocket."""
    sounds = sounds or {}

    async def index(request):
        return web.FileResponse(os.path.join(STATIC_DIR, "index.html"))

    async def picture(request):
        if flow.picture is None:
            raise web.HTTPNotFound()
        return web.Response(
            body=flow.picture,
            content_type="image/jpeg",
            headers={"Cache-Control": "no-store"},
        )

    async def websocket(request):
        ws = web.WebSocketResponse(heartbeat=10)
        await ws.prepare(request)
        clients.add(ws)
        logging.info("WebGui: Browser connected (%d in total)", len(clients))

        # A browser that (re)connects starts with whatever is current.
        await ws.send_str(json.dumps(flow.current_view()))

        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    flow.on_client(json.loads(msg.data))
                except ValueError:
                    logging.warning("WebGui: Invalid message %r", msg.data)
        finally:
            clients.remove(ws)
            logging.info("WebGui: Browser disconnected (%d left)", len(clients))

        return ws

    async def sound(request):
        path = sounds.get(request.match_info["name"])
        if path is None:
            raise web.HTTPNotFound()
        return web.FileResponse(path)

    app = web.Application()
    app.router.add_get("/", index)
    app.router.add_get("/sound/{name}.wav", sound)
    app.router.add_get("/ws", websocket)
    app.router.add_get("/picture/{id}.jpg", picture)
    app.router.add_static("/static", STATIC_DIR)
    app.router.add_static("/fonts", FONT_DIR)
    return app


class WebGui:
    """GUI module that replaces the Qt window with a web page."""

    def __init__(self, argv, config, comm):
        self._cfg = config
        self._comm = comm
        self._host = config.get("Gui", "web_host")
        self._port = config.getInt("Gui", "web_port")

    def run(self):
        asyncio.run(self._main())
        return 0

    async def _main(self):
        loop = asyncio.get_running_loop()
        stopped = asyncio.Event()
        clients = Clients()

        def publish(view):
            loop.create_task(clients.send_view(view))

        def background(fn, on_done):
            def finished(future):
                # Back on the event loop here.
                try:
                    result = future.result()
                except Exception as e:
                    logging.exception("WebGui: Background task failed: %s", e)
                    result = None
                if on_done is not None:
                    on_done(result)

            loop.run_in_executor(None, fn).add_done_callback(finished)

        flow = Flow(
            self._cfg,
            send=lambda event: self._comm.send(Workers.MASTER, event),
            publish=publish,
            call_later=loop.call_later,
            stop=stopped.set,
            postprocessor=make_postprocessor(self._cfg),
            background=background,
        )

        def on_message(message):
            # Runs in the event loop, handed over by the receiver thread.
            if message is None:
                stopped.set()
            elif (
                isinstance(message, StateMachine.CameraEvent)
                and message.name == "preview"
            ):
                if flow.is_preview_wanted and len(clients) > 0:
                    loop.create_task(clients.send_preview(message.picture.getvalue()))
            else:
                flow.on_state(message)

        def receive():
            # comm.iter blocks, so it gets a thread of its own. It ends with
            # the None the master broadcasts on exit and restart.
            for message in self._comm.iter(Workers.GUI):
                loop.call_soon_threadsafe(on_message, message)
            loop.call_soon_threadsafe(on_message, None)

        threading.Thread(target=receive, name="WebGuiReceiver", daemon=True).start()

        runner = web.AppRunner(make_app(flow, clients, sound_files(self._cfg)))
        await runner.setup()
        site = web.TCPSite(runner, self._host, self._port)
        await site.start()
        logging.info("WebGui: Open http://%s:%d/ in a browser", self._host, self._port)

        await stopped.wait()
        logging.info("WebGui: Shutting down")
        await runner.cleanup()
