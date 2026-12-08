"""Tests for the web GUI's server: page, picture and WebSocket protocol.

Uses aiohttp's test server with a real WebSocket connection. Each test runs
its own event loop through asyncio.run, so no pytest plugin is needed.
"""

import asyncio
import json
from io import BytesIO

from aiohttp import WSMsgType
from aiohttp.test_utils import TestClient, TestServer

from photobooth import StateMachine as sm
from photobooth.Config import Config
from photobooth.gui.WebGui.Flow import Flow
from photobooth.gui.WebGui.Server import Clients, make_app


def run(scenario, tmp_path):
    """Start the app with a Flow and run ``scenario(client, flow, sent, clients)``."""

    async def main():
        loop = asyncio.get_running_loop()
        clients = Clients()
        sent = []
        flow = Flow(
            Config(str(tmp_path / "photobooth.cfg")),
            send=sent.append,
            publish=lambda view: loop.create_task(clients.send_view(view)),
            call_later=loop.call_later,
        )
        async with TestClient(TestServer(make_app(flow, clients))) as client:
            await scenario(client, flow, sent, clients)

    asyncio.run(main())


async def receive_json(ws):
    msg = await asyncio.wait_for(ws.receive(), timeout=2)
    assert msg.type == WSMsgType.TEXT
    return json.loads(msg.data)


def test_page_and_assets_are_served(tmp_path):
    async def scenario(client, flow, sent, clients):
        for path in ("/", "/static/app.js", "/static/style.css"):
            resp = await client.get(path)
            assert resp.status == 200, path
        resp = await client.get("/fonts/AmaticSC-Bold.ttf")
        assert resp.status == 200

    run(scenario, tmp_path)


def test_new_browser_gets_current_view(tmp_path):
    async def scenario(client, flow, sent, clients):
        flow.on_state(sm.IdleState())
        ws = await client.ws_connect("/ws")
        assert (await receive_json(ws))["screen"] == "idle"
        await ws.close()

    run(scenario, tmp_path)


def test_state_changes_are_pushed(tmp_path):
    async def scenario(client, flow, sent, clients):
        ws = await client.ws_connect("/ws")
        assert (await receive_json(ws))["screen"] == "wait"

        flow.on_state(sm.IdleState())
        assert (await receive_json(ws))["screen"] == "idle"
        await ws.close()

    run(scenario, tmp_path)


def test_browser_trigger_reaches_master(tmp_path):
    async def scenario(client, flow, sent, clients):
        flow.on_state(sm.IdleState())
        ws = await client.ws_connect("/ws")
        await receive_json(ws)

        await ws.send_str(json.dumps({"action": "trigger"}))
        await ws.send_str("not json")  # must not break the connection
        await ws.send_str(json.dumps({"action": "trigger"}))
        await ws.send_str(json.dumps({"action": "escape"}))
        # The escape event shows the messages were processed in order.
        for _ in range(50):
            if len(sent) == 2:
                break
            await asyncio.sleep(0.01)

        assert [type(e).__name__ for e in sent] == ["GuiEvent", "TeardownEvent"]
        assert sent[0].name == "trigger"
        await ws.close()

    run(scenario, tmp_path)


def test_review_picture_is_served(tmp_path):
    async def scenario(client, flow, sent, clients):
        resp = await client.get("/picture/1.jpg")
        assert resp.status == 404

        flow.on_state(sm.ReviewState(BytesIO(b"\xff\xd8jpeg")))
        resp = await client.get(flow.view["picture"])
        assert resp.status == 200
        assert resp.content_type == "image/jpeg"
        assert await resp.read() == b"\xff\xd8jpeg"

    run(scenario, tmp_path)


def test_preview_frames_are_sent_as_binary(tmp_path):
    async def scenario(client, flow, sent, clients):
        ws = await client.ws_connect("/ws")
        await receive_json(ws)

        await clients.send_preview(b"\xff\xd8frame")
        msg = await asyncio.wait_for(ws.receive(), timeout=2)
        assert msg.type == WSMsgType.BINARY
        assert msg.data == b"\xff\xd8frame"
        await ws.close()

    run(scenario, tmp_path)
