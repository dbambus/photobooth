"""Tests for the web GUI's flow: views, timers and accepted input.

Runs without a web server; a fake clock stands in for the event loop.
"""

from io import BytesIO

import pytest

from photobooth import StateMachine as sm
from photobooth.Config import Config
from photobooth.gui.WebGui.Flow import Flow


class FakeClock:
    """Collects call_later callbacks and fires them on demand."""

    class Handle:
        def __init__(self, when, callback):
            self.when = when
            self.callback = callback
            self.cancelled = False

        def cancel(self):
            self.cancelled = True

    def __init__(self):
        self.now = 0.0
        self.handles = []

    def call_later(self, seconds, callback):
        handle = self.Handle(self.now + seconds, callback)
        self.handles.append(handle)
        return handle

    def advance(self, seconds):
        self.now += seconds
        due = [h for h in self.handles if not h.cancelled and h.when <= self.now]
        self.handles = [h for h in self.handles if h not in due]
        for handle in due:
            handle.callback()

    @property
    def pending(self):
        return [h for h in self.handles if not h.cancelled]


class Harness:
    def __init__(self, tmp_path, overrides=None):
        self.config = Config(str(tmp_path / "photobooth.cfg"))
        for (section, key), value in (overrides or {}).items():
            self.config.set(section, key, str(value))

        self.sent = []
        self.views = []
        self.stopped = False
        self.clock = FakeClock()
        self.flow = Flow(
            self.config,
            send=self.sent.append,
            publish=self.views.append,
            call_later=self.clock.call_later,
            stop=self._stop,
        )

    def _stop(self):
        self.stopped = True

    def sent_names(self):
        return [getattr(e, "name", type(e).__name__) for e in self.sent]

    @property
    def screen(self):
        return self.flow.view["screen"]


@pytest.fixture
def h(tmp_path):
    return Harness(tmp_path)


def make(tmp_path, overrides):
    return Harness(tmp_path, overrides)


def test_initial_view_before_any_state(h):
    assert h.flow.view == {"screen": "wait", "message": "connecting"}


def test_welcome_start_only_on_welcome_screen(h):
    h.flow.on_client({"action": "start"})
    assert h.sent == []

    h.flow.on_state(sm.WelcomeState())
    assert h.screen == "welcome"
    h.flow.on_client({"action": "start"})
    assert h.sent_names() == ["start"]


def test_idle_accepts_one_trigger_only(h):
    h.flow.on_state(sm.IdleState())
    h.flow.on_client({"action": "trigger"})
    h.flow.on_client({"action": "trigger"})
    assert h.sent_names() == ["trigger"]


def test_trigger_ignored_outside_idle(h):
    h.flow.on_state(sm.GreeterState())
    h.flow.on_client({"action": "trigger"})
    assert h.sent == []


def test_boomerang_only_when_enabled(tmp_path):
    off = make(tmp_path, {})
    off.flow.on_state(sm.IdleState())
    assert off.flow.view["boomerang"] is False
    off.flow.on_client({"action": "triggerVideo"})
    assert off.sent == []

    on = make(tmp_path, {("GIF", "enable"): True})
    on.flow.on_state(sm.IdleState())
    on.flow.on_client({"action": "triggerVideo"})
    assert on.sent_names() == ["triggerVideo"]


def test_greeter_moves_on_after_greeter_time(tmp_path):
    h = make(tmp_path, {("Photobooth", "greeter_time"): 3})
    h.flow.on_state(sm.GreeterState())
    assert h.flow.view["seconds"] == 3

    h.clock.advance(2.9)
    assert h.sent == []
    h.clock.advance(0.2)
    assert h.sent_names() == ["countdown"]


def test_greeter_can_be_skipped_by_tap(h):
    h.flow.on_state(sm.GreeterState())
    h.flow.on_client({"action": "countdown"})
    assert h.sent_names() == ["countdown"]


def test_greeter_shows_grid_without_skipped_cells(tmp_path):
    h = make(
        tmp_path,
        {("Picture", "num_x"): 2, ("Picture", "num_y"): 2, ("Picture", "skip"): "4, 9"},
    )
    h.flow.on_state(sm.GreeterState())
    assert h.flow.view["num_x"] == 2
    assert h.flow.view["skip"] == [4]


def test_countdown_triggers_capture(tmp_path):
    h = make(
        tmp_path,
        {("Photobooth", "countdown_time"): 5, ("Picture", "num_x"): 2},
    )
    h.flow.on_state(sm.CountdownState(1))
    assert h.flow.view["num_picture"] == 1
    assert h.flow.view["total"] == 2
    assert h.flow.is_preview_wanted

    h.clock.advance(5)
    assert h.sent_names() == ["capture"]


def test_state_change_cancels_pending_timer(h):
    h.flow.on_state(sm.GreeterState())
    # E.g. an error arrives before the greeter is over.
    h.flow.on_state(sm.ErrorState("Camera", "gone", sm.IdleState(), True))
    h.clock.advance(60)
    assert h.sent == []


def test_capture_expects_measured_duration(h):
    h.flow.on_state(sm.CaptureState(1, sm.CAPMODE_STATIC))
    assert h.flow.view["expected"] == 2.5
    assert not h.flow.is_preview_wanted


def test_review_serves_picture_and_moves_on(tmp_path):
    h = make(tmp_path, {("Photobooth", "display_time"): 4})
    h.flow.on_state(sm.ReviewState(BytesIO(b"jpeg-1")))
    assert h.flow.picture == b"jpeg-1"
    first_url = h.flow.view["picture"]

    h.clock.advance(4)
    assert h.sent_names() == ["postprocess"]

    # Every picture gets a new URL, so the browser never shows a cached one.
    h.flow.on_state(sm.ReviewState(BytesIO(b"jpeg-2")))
    assert h.flow.view["picture"] != first_url


def test_postprocess_returns_to_idle(h):
    h.flow.on_state(sm.PostprocessState())
    assert h.sent_names() == ["idle"]


def test_error_retry_and_abort(h):
    h.flow.on_client({"action": "retry"})
    assert h.sent == []

    h.flow.on_state(sm.ErrorState("Camera", "USB hiccup", sm.IdleState(), True))
    assert h.flow.view["origin"] == "Camera"
    assert h.flow.view["message"] == "USB hiccup"
    h.flow.on_client({"action": "retry"})
    h.flow.on_client({"action": "abort"})
    assert h.sent_names() == ["retry", "abort"]


def test_escape_goes_to_welcome_but_not_from_welcome(h):
    h.flow.on_state(sm.WelcomeState())
    h.flow.on_client({"action": "escape"})
    assert h.sent == []

    h.flow.on_state(sm.IdleState())
    h.flow.on_client({"action": "escape"})
    assert isinstance(h.sent[-1], sm.TeardownEvent)
    assert h.sent[-1].target == sm.TeardownEvent.WELCOME


def test_teardown_to_welcome_acknowledges(h):
    h.flow.on_state(sm.TeardownState(sm.TeardownEvent.WELCOME))
    assert h.sent_names() == ["welcome"]
    assert not h.stopped


@pytest.mark.parametrize("target", [sm.TeardownEvent.EXIT, sm.TeardownEvent.RESTART])
def test_teardown_exit_stops_gui(h, target):
    h.flow.on_state(sm.TeardownState(target))
    assert h.stopped


def test_teardown_shows_restart_or_shutdown(h):
    h.flow.on_state(sm.TeardownState(sm.TeardownEvent.RESTART))
    assert h.flow.view["message"] == "restarting"
    h.flow.on_state(sm.TeardownState(sm.TeardownEvent.EXIT))
    assert h.flow.view["message"] == "shutdown"


def test_settings_only_on_welcome_and_restart(h):
    h.flow.on_state(sm.IdleState())
    assert not h.flow.can_configure
    h.flow.on_state(sm.WelcomeState())
    assert h.flow.can_configure

    h.flow.restart()
    assert isinstance(h.sent[-1], sm.TeardownEvent)
    assert h.sent[-1].target == sm.TeardownEvent.RESTART
    assert not h.flow.can_configure


def test_hide_cursor_is_passed_on(tmp_path):
    h = make(tmp_path, {("Gui", "hide_cursor"): True})
    h.flow.on_state(sm.IdleState())
    assert h.flow.view["hideCursor"] is True


def test_every_view_is_published(h):
    h.flow.on_state(sm.StartupState())
    h.flow.on_state(sm.IdleState())
    assert [v["screen"] for v in h.views] == ["wait", "idle"]


@pytest.mark.parametrize("message", [None, "text", {}, {"action": "bogus"}])
def test_garbage_from_browser_is_ignored(h, message):
    h.flow.on_state(sm.IdleState())
    h.flow.on_client(message)
    assert h.sent == []


def test_current_view_tells_how_long_it_is_showing(h, monkeypatch):
    now = [100.0]
    monkeypatch.setattr("photobooth.gui.WebGui.Flow.time.monotonic", lambda: now[0])
    h.flow.on_state(sm.CountdownState(1))
    now[0] += 2.5

    view = h.flow.current_view()
    assert view["screen"] == "countdown"
    assert view["elapsed"] == 2.5
    # The published view itself stays untouched.
    assert "elapsed" not in h.flow.view


# -- Printing ----------------------------------------------------------------


def jpeg_bytes():
    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", (30, 20), (200, 100, 50)).save(buffer, format="JPEG")
    return buffer.getvalue()


class FakePrinting:
    """Stands in for GuiPostprocessor; records what would be printed."""

    class Offer:
        def __init__(self, label, action):
            self.label = label
            self.action = action

    def __init__(self, connected=True, confirmation=True):
        self.connected = connected
        self.confirmation = confirmation
        self.printed = []

    def get(self, picture):
        if not (self.connected and self.confirmation):
            return []
        return [self.Offer("Print", lambda: self.printed.append(picture.size))]

    def do(self, picture):
        if self.connected and not self.confirmation:
            self.printed.append(picture.size)


class Deferred:
    """``background`` that keeps the jobs until ``finish`` is called."""

    def __init__(self):
        self.jobs = []

    def __call__(self, fn, on_done):
        self.jobs.append((fn, on_done))

    def finish(self):
        jobs, self.jobs = self.jobs, []
        for fn, on_done in jobs:
            result = fn()
            if on_done is not None:
                on_done(result)


def printing_harness(tmp_path, printing, background=None, overrides=None):
    h = Harness(tmp_path, overrides)
    h.flow = Flow(
        h.config,
        send=h.sent.append,
        publish=h.views.append,
        call_later=h.clock.call_later,
        postprocessor=printing,
        background=background,
    )
    h.flow.on_state(sm.ReviewState(BytesIO(jpeg_bytes())))
    h.sent.clear()
    return h


def test_print_is_offered_and_confirmed(tmp_path):
    printing = FakePrinting()
    h = printing_harness(
        tmp_path, printing, overrides={("Photobooth", "postprocess_time"): 5}
    )

    h.flow.on_state(sm.PostprocessState())
    assert h.screen == "postprocess"
    assert h.flow.view["label"] == "Print"
    assert h.flow.view["seconds"] == 5
    assert h.flow.view["picture"].endswith(".jpg")

    h.flow.on_client({"action": "confirm"})
    h.flow.on_client({"action": "confirm"})  # a second tap prints nothing
    assert printing.printed == [(30, 20)]
    assert h.sent_names() == ["idle"]

    # The timeout was cancelled with the confirmation.
    h.clock.advance(60)
    assert h.sent_names() == ["idle"]


def test_print_offer_times_out_to_idle(tmp_path):
    printing = FakePrinting()
    h = printing_harness(
        tmp_path, printing, overrides={("Photobooth", "postprocess_time"): 5}
    )
    h.flow.on_state(sm.PostprocessState())
    h.clock.advance(5)
    assert h.sent_names() == ["idle"]
    assert printing.printed == []


def test_no_offer_without_printer(tmp_path):
    h = printing_harness(tmp_path, FakePrinting(connected=False))
    h.flow.on_state(sm.PostprocessState())
    assert h.sent_names() == ["idle"]
    assert h.screen != "postprocess"


def test_confirm_ignored_on_other_screens(tmp_path):
    printing = FakePrinting()
    h = printing_harness(tmp_path, printing)
    h.flow.on_client({"action": "confirm"})
    assert printing.printed == []
    assert h.sent == []


def test_print_without_confirmation_starts_on_review(tmp_path):
    printing = FakePrinting(confirmation=False)
    h = printing_harness(tmp_path, printing)
    assert printing.printed == [(30, 20)]

    h.flow.on_state(sm.PostprocessState())
    assert h.sent_names() == ["idle"]


def test_printer_check_runs_in_background(tmp_path):
    background = Deferred()
    h = printing_harness(tmp_path, FakePrinting(), background=background)
    h.flow.on_state(sm.PostprocessState())
    # Nothing shown until CUPS has answered.
    assert h.screen == "review"

    background.finish()
    assert h.screen == "postprocess"


def test_late_printer_answer_is_dropped(tmp_path):
    background = Deferred()
    h = printing_harness(tmp_path, FakePrinting(), background=background)
    h.flow.on_state(sm.PostprocessState())
    # The guest pressed Escape while CUPS was still thinking.
    h.flow.on_state(sm.TeardownState(sm.TeardownEvent.WELCOME))
    h.flow.on_state(sm.WelcomeState())

    background.finish()
    assert h.screen == "welcome"
    assert "idle" not in h.sent_names()


# -- Sound -------------------------------------------------------------------


def test_countdown_view_carries_sound_settings(tmp_path):
    off = make(tmp_path, {})
    off.flow.on_state(sm.CountdownState(1))
    assert off.flow.view["sound"] is None

    on = make(tmp_path, {("Audio", "enable"): True, ("Audio", "volume"): 0.5})
    on.flow.on_state(sm.CountdownState(1))
    assert on.flow.view["sound"] == {"volume": 0.5}
