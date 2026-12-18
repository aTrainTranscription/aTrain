"""Settings is sent to a spawned child process for GPU work, so it must stay picklable.

check_file is the extension check on the server. It also runs for a file that the file
dialog in the browser would not offer."""

import io
import pickle
from pathlib import Path

import pytest
from aTrain_core.settings import (
    ComputeType,
    Device,
    Settings,
    check_file,
    check_inputs_transcribe,
)


def make_settings(file) -> Settings:
    return Settings(
        file=file,
        file_id="id",
        file_name="a.mp3",
        model="tiny",
        language="en",
        speaker_detection=False,
        speaker_count=None,
        device=Device.GPU,
        compute_type=ComputeType.INT8,
        timestamp="t",
        temperature=None,
    )


def test_file_is_stored_as_path():
    assert make_settings("a.mp3").file == Path("a.mp3")


def test_settings_survive_pickling():
    settings = make_settings(Path("a.mp3"))
    assert pickle.loads(pickle.dumps(settings)) == settings  # noqa: S301  own data


def test_open_file_object_is_rejected():
    with pytest.raises(TypeError):
        make_settings(io.BytesIO(b"audio"))


@pytest.mark.parametrize("name", ["interview.mp3", "INTERVIEW.MP3", "talk.final.wav", "clip.mp4"])
def test_media_extensions_are_accepted(name):
    assert check_file(name)


@pytest.mark.parametrize(
    "name",
    ["notes.txt", "setup.exe", "page.html", "interview.mp3.exe", "interview", ".mp3", ""],
)
def test_other_extensions_are_rejected(name):
    assert not check_file(name)


def test_wrong_extension_stops_the_input_check():
    with pytest.raises(ValueError, match="Incorrect input"):
        check_inputs_transcribe("notes.txt", "tiny", "en", Device.CPU)
