"""Tests for aTrain/utils/keep_awake.py and where the app holds the sleep lock.

The lock is held only while a transcription or a model download runs, not for
the whole life of the server. wakepy is replaced by a recorder, so no test
touches the real power management.
"""

import inspect
from concurrent.futures.process import BrokenProcessPool
from contextlib import contextmanager
from pathlib import Path

import aTrain.app as atrain_app
import pytest
import wakepy
from aTrain.utils import keep_awake, models, transcription
from nicegui import app, run, ui
from nicegui.run import SubprocessException


class Lock:
    """What the fake wakepy lock saw: its enter/exit events and whether it is held now."""

    def __init__(self):
        self.events: list[str] = []
        self.active = False

    @contextmanager
    def running(self, *args, **kwargs):
        self.events.append("enter")
        self.active = True
        try:
            yield
        finally:
            self.active = False
            self.events.append("exit")


@pytest.fixture
def fake_wakepy(monkeypatch):
    lock = Lock()
    monkeypatch.setattr(wakepy.keep, "running", lock.running)
    return lock


def test_keep_awake_enters_and_exits_the_wakepy_lock(fake_wakepy, monkeypatch):
    monkeypatch.setattr(keep_awake, "FLATPAK", False)
    with keep_awake.keep_awake():
        assert fake_wakepy.events == ["enter"]
    assert fake_wakepy.events == ["enter", "exit"]


def test_keep_awake_does_nothing_on_flatpak(fake_wakepy, monkeypatch):
    monkeypatch.setattr(keep_awake, "FLATPAK", True)
    with keep_awake.keep_awake():
        pass
    assert fake_wakepy.events == []


def test_app_no_longer_holds_the_lock_around_the_whole_server():
    # The lock moved to the work itself; a regression would hold it while idle.
    assert "keep.running" not in inspect.getsource(atrain_app)


async def _stopped(func, *args, **kwargs):
    raise BrokenProcessPool()


async def _failed(func, *args, **kwargs):
    raise SubprocessException(OSError, "connection reset", "")


async def _fine(func, *args, **kwargs):
    # None would mean the worker never ran (a stop), so return what a finished job returns.
    return "file-id"


@pytest.fixture
def watched_worker(fake_wakepy, monkeypatch):
    """A worker that notes whether the lock was held while it ran."""
    monkeypatch.setattr(keep_awake, "FLATPAK", False)
    seen = []

    def make(outcome):
        async def worker(func, *args, **kwargs):
            seen.append(fake_wakepy.active)
            return await outcome(func, *args, **kwargs)

        monkeypatch.setattr(run, "cpu_bound", worker)
        return seen

    return make


OUTCOMES = [
    pytest.param(_fine, id="success"),
    pytest.param(_stopped, id="stop"),
    pytest.param(_failed, id="error"),
]


@pytest.fixture
def stub_download_page(monkeypatch):
    for name in ("dialog_download", "close_dialog_download", "dialog_error", "setup_process_pool"):
        monkeypatch.setattr(models, name, lambda *args, **kwargs: None)
    monkeypatch.setattr(models, "remove_model", lambda *args: None)
    monkeypatch.setattr(models, "check_internet", lambda: None)
    monkeypatch.setattr(ui.navigate, "reload", lambda: None)


@pytest.mark.parametrize("outcome", OUTCOMES)
async def test_download_model_holds_the_lock_while_the_worker_runs(
    stub_download_page, watched_worker, fake_wakepy, outcome
):
    seen = watched_worker(outcome)

    await models.download_model("large-v3-turbo")

    assert seen == [True]
    assert fake_wakepy.events == ["enter", "exit"]


@pytest.fixture
def stub_pipeline(monkeypatch):
    for name in (
        "dialog_process",
        "close_dialog_process",
        "dialog_finished",
        "dialog_error",
        "setup_process_pool",
        "check_inputs_transcribe",
        "delete_transcription",
    ):
        monkeypatch.setattr(transcription, name, lambda *args, **kwargs: None)
    monkeypatch.setattr(ui.navigate, "reload", lambda: None)
    monkeypatch.setattr(
        "aTrain_core.transcribe.prepare_transcription",
        lambda path: (path, "file-id", "2024-01-01 10-00-00"),
    )
    monkeypatch.setattr(transcription, "Settings", lambda **kwargs: kwargs)
    monkeypatch.setitem(app.storage.general, "compute_type", "int8")


@pytest.mark.parametrize("outcome", OUTCOMES)
async def test_run_pipeline_holds_the_lock_while_the_worker_runs(
    stub_pipeline, watched_worker, fake_wakepy, outcome
):
    seen = watched_worker(outcome)

    await transcription.run_pipeline(
        transcription.UploadPayload(name="talk.mp3", path=Path("talk.mp3"))
    )

    assert seen == [True]
    assert fake_wakepy.events == ["enter", "exit"]
