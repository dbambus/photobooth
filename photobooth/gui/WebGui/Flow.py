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

"""What the web GUI shows and when it moves on - without any web server.

The browser only displays the current *view* and reports what the guest
did. Everything that decides how the photobooth proceeds lives here: the
timers between the screens, which input is accepted when, and which event
goes back to the master. A browser that crashes or reloads therefore never
leaves the photobooth stuck halfway; it simply gets the current view again.

Kept free of asyncio and aiohttp, so it can be tested with a fake clock.
"""

import logging
import time
from io import BytesIO

from PIL import Image

from ... import StateMachine
from ...StateMachine import GuiEvent, TeardownEvent

# Assumed duration of a shot until the first one has been measured.
DEFAULT_CAPTURE_SECONDS = 2.5
# Number of recent shots the expected capture duration is averaged over.
CAPTURE_HISTORY = 5


class Flow:
    """Turns states from the master into views for the browser.

    :param send: called with an event for the master
    :param publish: called with the new view (a JSON-serialisable dict)
    :param call_later: ``call_later(seconds, callback)`` returning a handle
        with ``cancel()``, e.g. ``asyncio.get_running_loop().call_later``
    :param stop: called once the GUI has to shut down
    :param postprocessor: offers and runs printing, a
        :class:`~photobooth.gui.GuiPostprocessor.GuiPostprocessor`; None if
        printing is off
    :param background: ``background(fn, on_done)`` runs ``fn`` outside the
        event loop and hands its result to ``on_done`` back on the loop.
        Asking CUPS whether the printer is there, and printing itself, can
        take seconds and must not freeze the preview.
    """

    def __init__(
        self,
        config,
        send,
        publish,
        call_later,
        stop=lambda: None,
        postprocessor=None,
        background=None,
    ):
        self._send = send
        self._publish = publish
        self._call_later = call_later
        self._stop = stop
        self._postprocessor = postprocessor
        self._background = background or _runNow

        self._greeter_time = config.getInt("Photobooth", "greeter_time")
        self._countdown_time = config.getInt("Photobooth", "countdown_time")
        self._display_time = config.getInt("Photobooth", "display_time")
        self._postprocess_time = config.getInt("Photobooth", "postprocess_time")
        self._is_gif_enabled = config.getBool("GIF", "enable")
        self._hide_cursor = config.getBool("Gui", "hide_cursor")
        self._sound = (
            {"volume": config.getFloat("Audio", "volume")}
            if config.getBool("Audio", "enable")
            else None
        )

        num_x = config.getInt("Picture", "num_x")
        num_y = config.getInt("Picture", "num_y")
        skip = [
            i for i in config.getIntList("Picture", "skip") if 1 <= i <= num_x * num_y
        ]
        self._grid = {"num_x": num_x, "num_y": num_y, "skip": skip}
        self._total_pictures = max(num_x * num_y - len(skip), 1)

        self._timers = []
        self._is_trigger = False
        self._is_escape = False
        self._picture = None
        self._picture_id = 0
        # Counts the states received, so a result that comes back from the
        # background after the photobooth moved on can be recognised.
        self._state_serial = 0
        self._offers = []

        self._capture_durations = []
        self._capture_started = None

        self.view = {"screen": "wait", "message": "connecting"}
        self._view_shown = time.monotonic()

    # -- Input from the master ---------------------------------------------

    def on_state(self, state):
        """Handle a state (or a camera event) received from the master."""
        if isinstance(state, StateMachine.CameraEvent):
            # Preview frames bypass the view; the server streams them.
            return

        self._cancelTimers()
        self._state_serial += 1
        self._offers = []
        self._is_trigger = False
        self._is_escape = True

        handler = {
            StateMachine.WelcomeState: self._welcome,
            StateMachine.StartupState: self._startup,
            StateMachine.IdleState: self._idle,
            StateMachine.GreeterState: self._greeter,
            StateMachine.CountdownState: self._countdown,
            StateMachine.CaptureState: self._capture,
            StateMachine.AssembleState: self._assemble,
            StateMachine.ReviewState: self._review,
            StateMachine.PostprocessState: self._postprocess,
            StateMachine.ErrorState: self._error,
            StateMachine.TeardownState: self._teardown,
        }.get(type(state))

        if handler is None:
            logging.warning('WebGui: No view for state "%s"', state)
            return

        handler(state)

    @property
    def picture(self):
        """JPEG bytes of the picture currently shown on the review screen."""
        return self._picture

    @property
    def is_preview_wanted(self):
        return self.view.get("screen") == "countdown"

    @property
    def can_configure(self):
        """Settings may only change on the welcome screen, like in the Qt GUI."""
        return self.view.get("screen") == "welcome"

    def restart(self):
        """Restart the photobooth, e.g. to apply changed settings."""
        self._cancelTimers()
        self._is_trigger = False
        self._is_escape = False
        self._show("wait", message="restarting")
        self._send(TeardownEvent(TeardownEvent.RESTART))

    # -- Input from the browser --------------------------------------------

    def on_client(self, message):
        """Handle a message sent by the browser, e.g. ``{"action": "trigger"}``."""
        action = message.get("action") if isinstance(message, dict) else None

        if action in ("trigger", "triggerVideo"):
            self._trigger(action)
        elif action == "escape":
            if self._is_escape:
                self._send(TeardownEvent(TeardownEvent.WELCOME))
        elif action == "countdown" and self.view["screen"] == "greeter":
            # Skip the rest of the greeter. Its timer fires anyway later on,
            # which the countdown state simply ignores.
            self._send(GuiEvent("countdown"))
        elif action == "start" and self.view["screen"] == "welcome":
            self._send(GuiEvent("start"))
        elif action == "confirm" and self.view["screen"] == "postprocess":
            self._confirm()
        elif action in ("retry", "abort") and self.view["screen"] == "error":
            self._send(GuiEvent(action))
        else:
            logging.debug("WebGui: Ignoring client message %r", message)

    def _trigger(self, name):
        # Same lock as the Qt GUI: a trigger is accepted once per idle
        # screen, and the boomerang only when it is switched on.
        if not self._is_trigger:
            return
        if name == "triggerVideo" and not self._is_gif_enabled:
            return

        self._is_trigger = False
        self._send(GuiEvent(name))

    # -- Views ---------------------------------------------------------------

    def _show(self, screen, **fields):
        self.view = {"screen": screen, "hideCursor": self._hide_cursor, **fields}
        self._view_shown = time.monotonic()
        self._publish(self.view)

    def current_view(self):
        """The current view for a browser that connects only now.

        Carries how long the view has been showing already, so a browser
        that reloads in the middle of a countdown picks it up where it is
        instead of starting over.
        """
        elapsed = time.monotonic() - self._view_shown
        return {**self.view, "elapsed": round(elapsed, 2)}

    def _after(self, seconds, event_name):
        handle = self._call_later(seconds, lambda: self._send(GuiEvent(event_name)))
        self._timers.append(handle)

    def _cancelTimers(self):
        for handle in self._timers:
            handle.cancel()
        self._timers = []

    def _welcome(self, state):
        self._is_escape = False
        self._show("welcome")

    def _startup(self, state):
        self._show("wait", message="starting")

    def _idle(self, state):
        self._is_trigger = True
        self._show("idle", boomerang=self._is_gif_enabled)

    def _greeter(self, state):
        self._show(
            "greeter",
            seconds=self._greeter_time,
            boomerang=bool(state.gif),
            **self._grid,
        )
        self._after(self._greeter_time, "countdown")

    def _countdown(self, state):
        # Reached again after a shot when further pictures follow.
        self._noteCaptureFinished()
        self._show(
            "countdown",
            seconds=self._countdown_time,
            num_picture=state.num_picture,
            total=self._total_pictures,
            sound=self._sound,
        )
        self._after(self._countdown_time, "capture")

    def _capture(self, state):
        self._capture_started = time.monotonic()
        self._show(
            "capture",
            num_picture=state.num_picture,
            total=self._total_pictures,
            expected=round(self._expectedCaptureDuration(), 2),
            boomerang=bool(state.gif),
        )

    def _assemble(self, state):
        self._noteCaptureFinished()
        self._show("wait", message="processing")

    def _review(self, state):
        picture = state.picture
        if hasattr(picture, "getvalue"):
            picture = picture.getvalue()
        self._picture = picture
        self._picture_id += 1

        self._show(
            "review",
            picture="/picture/{}.jpg".format(self._picture_id),
            seconds=self._display_time,
        )
        self._after(self._display_time, "postprocess")

        if self._postprocessor is not None:
            # Printing without confirmation starts right away, like in the
            # Qt GUI.
            postprocessor = self._postprocessor
            self._background(lambda: postprocessor.do(_toImage(picture)), None)

    def _postprocess(self, state):
        if self._postprocessor is None or self._picture is None:
            self._send(GuiEvent("idle"))
            return

        # Whether there is anything to offer depends on the printer being
        # connected right now, which is a question to CUPS.
        serial = self._state_serial
        postprocessor = self._postprocessor
        picture = self._picture
        self._background(
            lambda: postprocessor.get(_toImage(picture)),
            lambda offers: self._offer(serial, offers),
        )

    def _offer(self, serial, offers):
        if serial != self._state_serial:
            return  # The photobooth has moved on meanwhile.

        if not offers:
            # Nothing to confirm, e.g. the printer is unplugged.
            self._send(GuiEvent("idle"))
            return

        # Like the Qt GUI this offers a single thing to confirm - printing.
        self._offers = offers
        self._show(
            "postprocess",
            picture="/picture/{}.jpg".format(self._picture_id),
            label=offers[0].label,
            seconds=self._postprocess_time,
        )
        self._after(self._postprocess_time, "idle")

    def _confirm(self):
        if not self._offers:
            return
        action = self._offers[0].action
        self._offers = []
        self._cancelTimers()
        self._background(action, None)
        self._send(GuiEvent("idle"))

    def _error(self, state):
        self._is_escape = False
        self._show("error", origin=state.origin, message=state.message)

    def _teardown(self, state):
        self._is_escape = False
        if state.target == TeardownEvent.WELCOME:
            self._send(GuiEvent("welcome"))
        else:
            restart = state.target == TeardownEvent.RESTART
            self._show("wait", message="restarting" if restart else "shutdown")
            self._stop()

    # -- Capture duration ----------------------------------------------------

    def _expectedCaptureDuration(self):
        if not self._capture_durations:
            return DEFAULT_CAPTURE_SECONDS
        return sum(self._capture_durations) / len(self._capture_durations)

    def _noteCaptureFinished(self):
        if self._capture_started is None:
            return
        self._capture_durations.append(time.monotonic() - self._capture_started)
        del self._capture_durations[:-CAPTURE_HISTORY]
        self._capture_started = None


def _runNow(fn, on_done):
    """Fallback for ``background``: run synchronously."""
    result = fn()
    if on_done is not None:
        on_done(result)


def _toImage(jpeg):
    """Decode the JPEG for the printer modules, which expect a PIL image."""
    image = Image.open(BytesIO(jpeg))
    image.load()
    return image
