"""Tests for the state machine that drives the photobooth.

These run without camera, GUI or GPIO: the communicator is replaced by a
stub that only records the broadcast states.
"""

import pytest

from photobooth import StateMachine as sm


class RecordingComm:
    def __init__(self):
        self.broadcasts = []

    def bcast(self, message):
        self.broadcasts.append(message)


@pytest.fixture
def ctx():
    """A context that has finished starting up and waits on the idle screen."""
    context = sm.Context(RecordingComm(), omit_welcome=True)
    context.handleEvent(sm.CameraEvent("ready"))
    assert isinstance(context.state, sm.IdleState)
    return context


def run_round(ctx, num_pictures=1):
    """Take one complete round from the idle screen back to the idle screen."""
    ctx.handleEvent(sm.GuiEvent("trigger"))
    assert isinstance(ctx.state, sm.GreeterState)
    ctx.handleEvent(sm.GuiEvent("countdown"))

    for num in range(1, num_pictures + 1):
        assert isinstance(ctx.state, sm.CountdownState)
        assert ctx.state.num_picture == num
        ctx.handleEvent(sm.GuiEvent("capture"))
        assert isinstance(ctx.state, sm.CaptureState)
        last = num == num_pictures
        ctx.handleEvent(sm.CameraEvent("assemble" if last else "countdown"))

    assert isinstance(ctx.state, sm.AssembleState)
    ctx.handleEvent(sm.CameraEvent("review", b"jpeg"))
    assert isinstance(ctx.state, sm.ReviewState)
    ctx.handleEvent(sm.GuiEvent("postprocess"))
    assert isinstance(ctx.state, sm.PostprocessState)
    ctx.handleEvent(sm.GuiEvent("idle"))
    assert isinstance(ctx.state, sm.IdleState)


def test_welcome_screen_first_without_run_flag():
    context = sm.Context(RecordingComm())
    assert isinstance(context.state, sm.WelcomeState)
    context.handleEvent(sm.GuiEvent("start"))
    assert isinstance(context.state, sm.StartupState)


def test_full_round_single_picture(ctx):
    run_round(ctx)


def test_full_round_four_pictures(ctx):
    run_round(ctx, num_pictures=4)


def test_rounds_can_be_repeated(ctx):
    run_round(ctx)
    run_round(ctx)


def test_every_state_change_is_broadcast(ctx):
    comm = ctx._comm
    before = len(comm.broadcasts)
    ctx.handleEvent(sm.GuiEvent("trigger"))
    assert len(comm.broadcasts) == before + 1
    assert isinstance(comm.broadcasts[-1], sm.GreeterState)


@pytest.mark.parametrize("event_cls", [sm.GuiEvent, sm.GpioEvent])
def test_gpio_and_gui_trigger_both_start_a_round(ctx, event_cls):
    ctx.handleEvent(event_cls("trigger"))
    assert isinstance(ctx.state, sm.GreeterState)


@pytest.mark.parametrize(
    "event",
    [
        sm.GuiEvent("trigger"),
        sm.GpioEvent("trigger"),
        sm.GuiEvent("triggerVideo"),
    ],
)
def test_second_trigger_in_greeter_is_ignored(ctx, event):
    # Regression: a bouncing button or a second press used to end up on
    # the error screen.
    ctx.handleEvent(sm.GuiEvent("trigger"))
    ctx.handleEvent(event)
    assert isinstance(ctx.state, sm.GreeterState)


def test_triggers_are_ignored_throughout_a_round(ctx):
    trigger = sm.GuiEvent("trigger")

    ctx.handleEvent(sm.GuiEvent("trigger"))
    ctx.handleEvent(trigger)
    ctx.handleEvent(sm.GuiEvent("countdown"))
    ctx.handleEvent(trigger)
    assert isinstance(ctx.state, sm.CountdownState)
    ctx.handleEvent(sm.GuiEvent("capture"))
    ctx.handleEvent(trigger)
    assert isinstance(ctx.state, sm.CaptureState)
    ctx.handleEvent(sm.CameraEvent("assemble"))
    ctx.handleEvent(trigger)
    assert isinstance(ctx.state, sm.AssembleState)
    ctx.handleEvent(sm.CameraEvent("review", b"jpeg"))
    ctx.handleEvent(trigger)
    assert isinstance(ctx.state, sm.ReviewState)
    ctx.handleEvent(sm.GuiEvent("postprocess"))
    ctx.handleEvent(trigger)
    assert isinstance(ctx.state, sm.PostprocessState)
    ctx.handleEvent(sm.GuiEvent("idle"))

    # The next round still starts normally.
    ctx.handleEvent(trigger)
    assert isinstance(ctx.state, sm.GreeterState)


def test_boomerang_trigger_sets_capture_mode(ctx):
    ctx.handleEvent(sm.GuiEvent("triggerVideo"))
    assert ctx.capturemode == sm.CAPMODE_BOOMERANG
    assert ctx.state.gif


def test_other_unknown_events_still_raise(ctx):
    with pytest.raises(TypeError):
        ctx.handleEvent(sm.GuiEvent("bogus"))


def test_error_retry_returns_to_previous_state(ctx):
    ctx.handleEvent(sm.GuiEvent("trigger"))
    ctx.handleEvent(sm.ErrorEvent("Camera", "USB hiccup"))
    assert isinstance(ctx.state, sm.ErrorState)
    assert ctx.state.origin == "Camera"

    ctx.handleEvent(sm.GuiEvent("retry"))
    assert isinstance(ctx.state, sm.GreeterState)


def test_error_abort_while_running_goes_to_idle(ctx):
    ctx.handleEvent(sm.GuiEvent("trigger"))
    ctx.handleEvent(sm.ErrorEvent("Camera", "USB hiccup"))
    ctx.handleEvent(sm.GuiEvent("abort"))
    assert isinstance(ctx.state, sm.IdleState)


def test_error_abort_during_startup_goes_to_welcome():
    context = sm.Context(RecordingComm(), omit_welcome=True)
    context.handleEvent(sm.ErrorEvent("Camera", "no camera found"))
    context.handleEvent(sm.GuiEvent("abort"))
    assert isinstance(context.state, sm.TeardownState)
    assert context.state.target == sm.TeardownEvent.WELCOME


@pytest.mark.parametrize(
    "target, exit_code",
    [(sm.TeardownEvent.EXIT, 0), (sm.TeardownEvent.RESTART, 123)],
)
def test_teardown_returns_exit_code(ctx, target, exit_code):
    assert ctx.handleEvent(sm.TeardownEvent(target)) == exit_code
    assert ctx.is_running is False
    # The processes are told to stop with a trailing None.
    assert ctx._comm.broadcasts[-1] is None
