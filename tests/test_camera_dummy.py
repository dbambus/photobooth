"""Run the camera pipeline end to end with CameraDummy.

Covers what happens in the camera process for one round: startup with a
test picture, capturing every shot of the grid and assembling them into
the final picture. No real camera, GUI or other process is involved; the
communicator is a stub that records what would have been sent.
"""

from io import BytesIO

import pytest
from PIL import Image

from photobooth import StateMachine as sm
from photobooth.Config import Config
from photobooth.Threading import Workers
from photobooth.camera import Camera
from photobooth.camera.CameraDummy import CameraDummy


class RecordingComm:
    def __init__(self):
        self.sent = []

    def send(self, target, message):
        self.sent.append((target, message))

    def empty(self, worker):
        return True

    def events(self, target):
        return [m for t, m in self.sent if t == target]


def make_config(tmp_path, overrides=None):
    # A file name that does not exist: only defaults.cfg is read.
    config = Config(str(tmp_path / "photobooth.cfg"))
    config.set("Camera", "module", "dummy")
    config.set("Photobooth", "show_preview", "False")
    for (section, key), value in (overrides or {}).items():
        config.set(section, key, str(value))
    return config


def run_round(camera, comm, num_pictures):
    camera.handleState(sm.StartupState())
    camera.handleState(sm.GreeterState())
    for num in range(1, num_pictures + 1):
        camera.handleState(sm.CaptureState(num, sm.CAPMODE_STATIC))
    camera.handleState(sm.AssembleState(sm.CAPMODE_STATIC))
    return comm.events(Workers.MASTER)


@pytest.mark.parametrize("num_x, num_y", [(1, 1), (2, 2)])
def test_round_produces_assembled_picture(tmp_path, num_x, num_y):
    config = make_config(
        tmp_path,
        {
            ("Picture", "num_x"): num_x,
            ("Picture", "num_y"): num_y,
            ("Picture", "size_x"): 1200,
            ("Picture", "size_y"): 800,
        },
    )
    comm = RecordingComm()
    camera = Camera(config, comm, CameraDummy)
    num_pictures = num_x * num_y

    events = run_round(camera, comm, num_pictures)

    names = [e.name for e in events]
    assert names == (
        ["ready"] + ["countdown"] * (num_pictures - 1) + ["assemble", "review"]
    )

    picture = Image.open(events[-1].picture)
    assert picture.format == "JPEG"
    assert picture.size == (1200, 800)


def test_single_shots_go_to_worker_when_kept(tmp_path):
    config = make_config(
        tmp_path,
        {
            ("Picture", "num_x"): 2,
            ("Picture", "num_y"): 1,
            ("Storage", "keep_pictures"): True,
        },
    )
    comm = RecordingComm()

    run_round(Camera(config, comm, CameraDummy), comm, 2)

    shots = comm.events(Workers.WORKER)
    assert [e.name for e in shots] == ["capture", "capture"]
    for shot in shots:
        assert isinstance(shot.picture, BytesIO)
        assert Image.open(shot.picture).size == (1920, 1280)


def test_single_shots_not_sent_when_not_kept(tmp_path):
    config = make_config(tmp_path, {("Storage", "keep_pictures"): False})
    comm = RecordingComm()

    run_round(Camera(config, comm, CameraDummy), comm, 1)

    assert comm.events(Workers.WORKER) == []


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_rotation(tmp_path, rotation):
    config = make_config(tmp_path, {("Camera", "rotation"): rotation})
    comm = RecordingComm()

    run_round(Camera(config, comm, CameraDummy), comm, 1)

    shot = comm.events(Workers.WORKER)[0]
    expected = (1280, 1920) if rotation in (90, 270) else (1920, 1280)
    assert Image.open(shot.picture).size == expected


def test_failing_camera_is_retried(tmp_path):
    class FlakyCamera(CameraDummy):
        failures = 1

        def getPicture(self):
            if FlakyCamera.failures > 0:
                FlakyCamera.failures -= 1
                return None
            return super().getPicture()

    config = make_config(tmp_path, {("Photobooth", "capture_error_retry"): 1})
    comm = RecordingComm()

    events = run_round(Camera(config, comm, FlakyCamera), comm, 1)

    assert events[-1].name == "review"


def test_camera_gives_up_after_retries(tmp_path):
    class BrokenCamera(CameraDummy):
        def getPicture(self):
            return None

    config = make_config(tmp_path, {("Photobooth", "capture_error_retry"): 1})

    with pytest.raises(RuntimeError, match="after 2 attempt"):
        Camera(config, RecordingComm(), BrokenCamera).startup()
