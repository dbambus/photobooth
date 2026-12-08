"""Tests for the web GUI's settings form, generated from defaults.cfg."""

import asyncio
import configparser

import pytest
from aiohttp.test_utils import TestClient, TestServer

from photobooth import StateMachine as sm
from photobooth.Config import Config
from photobooth.gui.WebGui import Settings
from photobooth.gui.WebGui.Flow import Flow
from photobooth.gui.WebGui.Server import Clients, make_app


@pytest.fixture
def config(tmp_path):
    return Config(str(tmp_path / "photobooth.cfg"))


def fields(config):
    return {
        (section["name"], field["key"]): field
        for section in Settings.schema(config)
        for field in section["fields"]
    }


# -- Schema ----------------------------------------------------------------


def test_every_default_becomes_a_field(config):
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(Settings.DEFAULTS_FILE)
    expected = {(s, k) for s in parser.sections() for k in parser[s]}
    assert set(fields(config)) == expected


def test_sections_come_in_the_listed_order(config):
    names = [section["name"] for section in Settings.schema(config)]
    listed = [name for name, _ in Settings.SECTIONS]
    assert names == [name for name in listed if name in names]
    assert Settings.schema(config)[0]["title"] == "Ablauf"


def test_comment_above_key_is_the_description(config):
    field = fields(config)[("Photobooth", "countdown_time")]
    assert (
        field["description"] == "Countdown length in seconds (shown before every shot)"
    )


def test_multiline_comment_is_joined(config):
    description = fields(config)[("Camera", "capture_raw")]["description"]
    assert description.startswith("Let the camera write a RAW file")
    assert "configuration, otherwise it has no effect." in description


@pytest.mark.parametrize(
    "key, kind",
    [
        (("Gpio", "enable"), "bool"),
        (("Photobooth", "countdown_time"), "int"),
        (("Audio", "volume"), "float"),
        (("Storage", "basedir"), "text"),
        (("Gui", "web_host"), "text"),
        (("Camera", "module"), "choice"),
        (("Camera", "rotation"), "choice"),
        (("Picture", "skip"), "intlist"),
        (("Mailer", "password"), "password"),
    ],
)
def test_kind_of_input_follows_default(config, key, kind):
    assert fields(config)[key]["type"] == kind


def test_module_choices_come_from_the_module_lists(config):
    f = fields(config)
    assert "dummy" in f[("Camera", "module")]["choices"]
    assert f[("Gui", "module")]["choices"] == ["PyQt5", "Web"]
    assert "PyCUPS" in f[("Printer", "module")]["choices"]


def test_schema_carries_current_values(config):
    config.set("Photobooth", "countdown_time", "4")
    config.set("Gpio", "enable", "True")
    f = fields(config)
    assert f[("Photobooth", "countdown_time")]["value"] == "4"
    assert f[("Photobooth", "countdown_time")]["default"] == "8"
    assert f[("Gpio", "enable")]["value"] is True
    assert f[("Gpio", "enable")]["default"] is False


def test_password_is_not_sent(config):
    config.set("Mailer", "password", "secret")
    field = fields(config)[("Mailer", "password")]
    assert field["value"] == ""
    assert field["is_set"] is True
    assert "secret" not in repr(Settings.schema(config))


# -- Applying values -------------------------------------------------------


def test_valid_values_are_stored(config):
    errors = Settings.apply(
        config,
        {
            "Photobooth": {"countdown_time": "5"},
            "Gpio": {"enable": True},
            "Audio": {"volume": "0.5"},
            "Camera": {"module": "dummy"},
            "Picture": {"skip": " 2, 3 "},
            "Storage": {"basedir": "%Y/%m"},
        },
    )
    assert errors == {}
    assert config.getInt("Photobooth", "countdown_time") == 5
    assert config.getBool("Gpio", "enable") is True
    assert config.getFloat("Audio", "volume") == 0.5
    assert config.get("Camera", "module") == "dummy"
    assert config.getIntList("Picture", "skip") == [2, 3]
    assert config.get("Storage", "basedir") == "%Y/%m"


@pytest.mark.parametrize(
    "values, name",
    [
        ({"Photobooth": {"countdown_time": "abc"}}, "Photobooth.countdown_time"),
        ({"Photobooth": {"countdown_time": "-1"}}, "Photobooth.countdown_time"),
        ({"Picture": {"num_x": "0"}}, "Picture.num_x"),
        ({"Audio": {"volume": "1.5"}}, "Audio.volume"),
        ({"Camera": {"module": "nikon"}}, "Camera.module"),
        ({"Gpio": {"enable": "yes"}}, "Gpio.enable"),
        ({"Picture": {"skip": "2;3"}}, "Picture.skip"),
        ({"Mailer": {"subject": "two\nlines"}}, "Mailer.subject"),
        ({"Camera": {"zoom": "2"}}, "Camera.zoom"),
        ({"Nope": {"key": "1"}}, "Nope.key"),
        ({"Photobooth": {"countdown_time": ["5"]}}, "Photobooth.countdown_time"),
    ],
)
def test_invalid_value_is_reported(config, values, name):
    assert name in Settings.apply(config, values)


def test_nothing_is_stored_if_one_value_is_invalid(config):
    errors = Settings.apply(
        config,
        {"Photobooth": {"countdown_time": "5", "greeter_time": "x"}},
    )
    assert list(errors) == ["Photobooth.greeter_time"]
    assert config.getInt("Photobooth", "countdown_time") == 8


def test_empty_password_keeps_the_old_one(config):
    config.set("Mailer", "password", "secret")
    assert Settings.apply(config, {"Mailer": {"password": ""}}) == {}
    assert config.get("Mailer", "password") == "secret"
    assert Settings.apply(config, {"Mailer": {"password": "new"}}) == {}
    assert config.get("Mailer", "password") == "new"


def test_values_survive_writing_and_reading(config):
    Settings.apply(config, {"Photobooth": {"countdown_time": "3"}})
    config.write()
    assert Config(config.filename).getInt("Photobooth", "countdown_time") == 3


# -- Server ----------------------------------------------------------------


def run(scenario, config, with_config=True):
    async def main():
        loop = asyncio.get_running_loop()
        clients = Clients()
        sent = []
        flow = Flow(
            config,
            send=sent.append,
            publish=lambda view: loop.create_task(clients.send_view(view)),
            call_later=loop.call_later,
        )
        app = make_app(flow, clients, config=config if with_config else None)
        async with TestClient(TestServer(app)) as client:
            await scenario(client, flow, sent)

    asyncio.run(main())


def test_settings_page_and_schema_are_served(config):
    async def scenario(client, flow, sent):
        for path in ("/settings", "/static/settings.js", "/static/settings.css"):
            assert (await client.get(path)).status == 200, path
        data = await (await client.get("/api/settings")).json()
        assert data["sections"][0]["name"] == "Photobooth"
        assert data["editable"] is False

        flow.on_state(sm.WelcomeState())
        data = await (await client.get("/api/settings")).json()
        assert data["editable"] is True
        assert data["instance"]

    run(scenario, config)


def test_saving_writes_config_and_restarts(config):
    async def scenario(client, flow, sent):
        flow.on_state(sm.WelcomeState())
        resp = await client.post(
            "/api/settings", json={"Photobooth": {"countdown_time": "4"}}
        )
        assert resp.status == 200
        assert Config(config.filename).getInt("Photobooth", "countdown_time") == 4
        assert isinstance(sent[-1], sm.TeardownEvent)
        assert sent[-1].target == sm.TeardownEvent.RESTART
        assert flow.view["message"] == "restarting"

    run(scenario, config)


def test_invalid_values_are_not_saved(config):
    async def scenario(client, flow, sent):
        flow.on_state(sm.WelcomeState())
        resp = await client.post(
            "/api/settings", json={"Photobooth": {"countdown_time": "x"}}
        )
        assert resp.status == 400
        assert "Photobooth.countdown_time" in (await resp.json())["errors"]
        assert sent == []

        resp = await client.post("/api/settings", data="no json")
        assert resp.status == 400

    run(scenario, config)


def test_saving_only_on_welcome_screen(config):
    async def scenario(client, flow, sent):
        flow.on_state(sm.IdleState())
        resp = await client.post(
            "/api/settings", json={"Photobooth": {"countdown_time": "4"}}
        )
        assert resp.status == 409
        assert sent == []

    run(scenario, config)


def test_settings_only_for_local_browser(config, monkeypatch):
    monkeypatch.setattr("photobooth.gui.WebGui.Server.is_local", lambda request: False)

    async def scenario(client, flow, sent):
        flow.on_state(sm.WelcomeState())
        assert (await client.get("/settings")).status == 403
        assert (await client.get("/api/settings")).status == 403
        resp = await client.post("/api/settings", json={})
        assert resp.status == 403
        # The photobooth itself stays reachable.
        assert (await client.get("/")).status == 200

    run(scenario, config)


def test_no_settings_without_config(config):
    async def scenario(client, flow, sent):
        assert (await client.get("/api/settings")).status == 404

    run(scenario, config, with_config=False)


class FakeRequest:
    def __init__(self, remote):
        self.remote = remote


@pytest.mark.parametrize(
    "remote, local",
    [
        ("127.0.0.1", True),
        ("::1", True),
        ("::ffff:127.0.0.1", True),
        ("192.168.1.20", False),
        ("10.0.0.127", False),
        (None, False),
    ],
)
def test_is_local(remote, local):
    from photobooth.gui.WebGui.Server import is_local

    assert is_local(FakeRequest(remote)) is local
