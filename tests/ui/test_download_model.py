"""Tests for aTrain/utils/models.py::download_model - what a failed download may delete (#334).

No page and no download is involved, but the module imports nicegui, so these
live in tests/ui. remove_model is faked because its default directory is the
real models folder.
"""

import asyncio
import shutil
from concurrent.futures.process import BrokenProcessPool

import pytest
from aTrain.utils import models
from nicegui import app, run, ui
from nicegui.app.app import State
from nicegui.run import SubprocessException


@pytest.fixture
def models_dir(tmp_path, monkeypatch):
    """Point MODELS_DIR at tmp_path and stub what download_model() touches besides
    the folder: the dialogs, the worker pool, the page reload and remove_model."""
    monkeypatch.setattr(models, "MODELS_DIR", tmp_path)
    monkeypatch.setattr(app, "_state", State.STARTED)  # a download runs only while the app is up
    monkeypatch.setattr(
        models,
        "remove_model",
        lambda model, *_: shutil.rmtree(tmp_path / model, ignore_errors=True),
    )
    for name in ("dialog_download", "close_dialog_download", "dialog_error", "setup_process_pool"):
        monkeypatch.setattr(models, name, lambda *args, **kwargs: None)
    monkeypatch.setattr(ui.navigate, "reload", lambda: None)
    return tmp_path


def _online():
    pass


def _offline():
    raise ConnectionError("We cannot reach Hugging Face")


async def _stopped(func, *args, **kwargs):
    raise BrokenProcessPool()  # the dialog's "stop" button tears the pool down


async def _cancelled(func, *args, **kwargs):
    raise asyncio.CancelledError()  # NiceGUI 4 after a stop


async def _not_run(func, *args, **kwargs):
    return None  # NiceGUI 3 after a stop while no worker ran


async def _failed(func, *args, **kwargs):
    raise SubprocessException(OSError, "connection reset", "")


@pytest.mark.parametrize(
    ("check_internet", "cpu_bound"),
    [
        pytest.param(_offline, _failed, id="offline"),  # fails before the worker runs
        pytest.param(_online, _stopped, id="stop"),
        pytest.param(_online, _cancelled, id="cancelled"),
        pytest.param(_online, _not_run, id="not-run"),
        pytest.param(_online, _failed, id="error"),
    ],
)
async def test_failed_download_keeps_a_folder_that_was_there_before(
    models_dir, monkeypatch, check_internet, cpu_bound
):
    weights = models_dir / "speaker-detection" / "embedding" / "pytorch_model.bin"
    weights.parent.mkdir(parents=True)
    weights.touch()
    monkeypatch.setattr(models, "check_internet", check_internet)
    monkeypatch.setattr(run, "cpu_bound", cpu_bound)

    await models.download_model("speaker-detection")

    assert weights.is_file(), "the failed download deleted the existing folder"


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(_stopped, id="stop"),
        pytest.param(_cancelled, id="cancelled"),
        pytest.param(_not_run, id="not-run"),
        pytest.param(_failed, id="error"),
    ],
)
async def test_failed_download_removes_the_folder_it_created(models_dir, monkeypatch, failure):
    async def partial_download(func, *args, model, **kwargs):
        (models_dir / model).mkdir()
        (models_dir / model / "model.bin").touch()
        await failure(func, *args, model=model, **kwargs)

    monkeypatch.setattr(models, "check_internet", _online)
    monkeypatch.setattr(run, "cpu_bound", partial_download)

    await models.download_model("large-v3-turbo")

    assert not (models_dir / "large-v3-turbo").exists(), "the failed download left its folder"


async def test_second_download_is_refused_while_one_runs(models_dir, monkeypatch):
    # After a page reload the running download has no dialog any more; a second
    # one into the same folder must not start.
    started, release, calls, notes = asyncio.Event(), asyncio.Event(), [], []

    async def running_download(func, *args, model, **kwargs):
        calls.append(model)
        started.set()
        await release.wait()
        return models_dir / model

    monkeypatch.setattr(models, "check_internet", _online)
    monkeypatch.setattr(run, "cpu_bound", running_download)
    monkeypatch.setattr(ui, "notify", lambda message, **kwargs: notes.append(message))

    first = asyncio.create_task(models.download_model("small"))
    await started.wait()
    try:
        await asyncio.wait_for(models.download_model("small"), timeout=5)
    except TimeoutError:
        pass  # the second download started and waits like the first one
    release.set()
    await first

    assert calls == ["small"], "a second download started"
    assert notes == ["Please wait until the small model has finished downloading."]
    assert models.downloading is None


async def test_finished_download_keeps_its_folder_when_the_page_is_gone(models_dir, monkeypatch):
    # The page reloads while the download runs (e.g. a model was deleted in a
    # second dialog), so closing the download dialog afterwards fails.
    async def finished_download(func, *args, model, **kwargs):
        (models_dir / model).mkdir()
        (models_dir / model / "model.bin").touch()
        return models_dir / model

    def page_gone():
        raise RuntimeError("The parent element this slot belongs to has been deleted.")

    monkeypatch.setattr(models, "check_internet", _online)
    monkeypatch.setattr(run, "cpu_bound", finished_download)
    monkeypatch.setattr(models, "close_dialog_download", page_gone)

    with pytest.raises(RuntimeError):
        await models.download_model("large-v3-turbo")

    assert (models_dir / "large-v3-turbo" / "model.bin").is_file(), (
        "the finished download was deleted"
    )
