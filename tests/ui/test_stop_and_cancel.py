"""Stop button and cancellation handling.

Most tests run against NiceGUI's real worker pools. `run.tear_down` (what
`stop_run` calls) is a no-op under pytest, so the `pools` fixture turns that
check off and gives each test its own pools.
"""

import asyncio
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from aTrain.utils import models, transcription
from aTrain.utils.stop import stop_run
from nicegui import app, helpers, run, ui
from nicegui.app.app import State


# Module level, so the worker process can unpickle them.
def _transcribe(settings):
    return settings  # the stubbed Settings is the file id


def _slow_transcribe(settings):
    time.sleep(60)


def _get_model(model, progress):
    return Path(model)


def _slow_get_model(model, progress):
    time.sleep(60)


@pytest.fixture(autouse=True)
def started_app(monkeypatch):
    """The handlers run only while the app is up; these tests do not start it."""
    monkeypatch.setattr(app, "_state", State.STARTED)


@pytest.fixture
def pools(monkeypatch):
    monkeypatch.setattr(helpers, "is_pytest", lambda: False)
    original = run.process_pool, run.thread_pool
    run.setup()
    run.thread_pool = ThreadPoolExecutor()
    yield
    run.reset()
    run.process_pool, run.thread_pool = original


@pytest.fixture
def pipeline(monkeypatch):
    """Stub run_pipeline's UI and file handling; record what it does."""
    import aTrain_core.transcribe as core_transcribe

    calls = []

    async def materialise(self, directory, filename):
        return directory / filename

    monkeypatch.setattr(transcription, "dialog_process", lambda progress: None)
    monkeypatch.setattr(transcription, "check_inputs_transcribe", lambda *a: None)
    monkeypatch.setattr(transcription, "close_dialog_process", lambda: None)
    monkeypatch.setattr(transcription, "delete_transcription", lambda f: calls.append("deleted"))
    monkeypatch.setattr(transcription, "dialog_finished", lambda f: calls.append(f"finished {f}"))
    monkeypatch.setattr(ui.navigate, "reload", lambda: calls.append("reload"))
    monkeypatch.setattr(transcription, "Settings", lambda **kw: kw["file_id"])
    monkeypatch.setattr(transcription, "ComputeType", lambda value: value)
    monkeypatch.setattr(transcription.UploadPayload, "materialise", materialise)
    monkeypatch.setattr(
        core_transcribe, "prepare_transcription", lambda path: (path, "file-id", "ts")
    )
    monkeypatch.setattr(core_transcribe, "transcribe", _transcribe)
    return calls


async def _transcribe_once():
    await transcription.run_pipeline(transcription.UploadPayload(name="a.wav"))


async def _shut_down_while_running(coro, monkeypatch, state: State) -> list:
    """Shut down the way NiceGUI does: set the app state, cancel the handler,
    then call run.tear_down(). Returns the workers still alive.

    In native mode run.tear_down() follows only after app.stop() has finished,
    so the handler can also see the app as stopped."""
    task = asyncio.create_task(coro)
    await asyncio.sleep(1)  # let the worker pick up the job
    workers = list(run.process_pool._processes.values())
    assert workers, "no worker started"
    monkeypatch.setattr(app, "_state", state)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    run.tear_down()
    for worker in workers:
        worker.join(timeout=5)
    return [worker for worker in workers if worker.is_alive()]


async def test_io_bound_works_after_stop(pools):
    stop_run()
    assert await run.io_bound(lambda: "ok") == "ok"


async def test_stop_kills_the_running_transcription(pools, pipeline, monkeypatch):
    import aTrain_core.transcribe as core_transcribe

    monkeypatch.setattr(core_transcribe, "transcribe", _slow_transcribe)
    task = asyncio.create_task(_transcribe_once())
    await asyncio.sleep(1)  # let the worker pick up the job
    stop_run()
    await asyncio.wait_for(task, timeout=10)
    assert pipeline == ["deleted", "reload"]

    monkeypatch.setattr(core_transcribe, "transcribe", _transcribe)
    await _transcribe_once()
    assert pipeline[-1] == "finished file-id"


async def test_stop_while_no_worker_runs_rebuilds_the_pool(pools, pipeline):
    """Stop during the upload: no job breaks, so no BrokenProcessPool is raised."""
    stop_run()
    await _transcribe_once()
    assert pipeline == ["deleted", "reload"], "a run that never transcribed counted as finished"

    await _transcribe_once()
    assert pipeline[-1] == "finished file-id"


async def test_pipeline_cancelled_takes_the_stop_path(pipeline, monkeypatch):
    """NiceGUI 4 raises CancelledError where NiceGUI 3 returns None."""

    async def cancelled(*args, **kwargs):
        raise asyncio.CancelledError

    rebuilt = []
    monkeypatch.setattr(run, "cpu_bound", cancelled)
    monkeypatch.setattr(transcription, "setup_process_pool", lambda: rebuilt.append(True))
    await _transcribe_once()
    assert pipeline == ["deleted", "reload"]
    assert rebuilt


async def test_download_after_stop_while_no_worker_runs(pools, monkeypatch, tmp_path):
    reloads = []
    monkeypatch.setattr(models, "MODELS_DIR", tmp_path)
    monkeypatch.setattr(models, "get_model", _get_model)
    monkeypatch.setattr(models, "check_internet", lambda: None)
    monkeypatch.setattr(models, "remove_model", lambda model: None)
    monkeypatch.setattr(models, "dialog_download", lambda progress, model: None)
    monkeypatch.setattr(models, "close_dialog_download", lambda: None)
    monkeypatch.setattr(models, "dialog_error", lambda *a, **kw: pytest.fail("download failed"))
    monkeypatch.setattr(ui.navigate, "reload", lambda: reloads.append(True))

    stop_run()
    await models.download_model("tiny")
    assert await run.cpu_bound(_get_model, model="tiny", progress=None) == Path("tiny")
    assert reloads == [True]


SHUTDOWN_STATES = [
    pytest.param(State.STOPPING, id="stopping"),
    pytest.param(State.STOPPED, id="stopped"),
]


@pytest.mark.parametrize("state", SHUTDOWN_STATES)
async def test_shutdown_kills_the_running_transcription(pools, pipeline, monkeypatch, state):
    import aTrain_core.transcribe as core_transcribe

    monkeypatch.setattr(core_transcribe, "transcribe", _slow_transcribe)
    alive = await _shut_down_while_running(_transcribe_once(), monkeypatch, state)
    assert not alive, "the worker survived the shutdown"
    # The worker still writes to the folder until tear_down(), so a quit leaves it.
    assert pipeline == [], "the quit deleted the half-finished run"


@pytest.mark.parametrize("state", SHUTDOWN_STATES)
async def test_shutdown_kills_the_running_download(pools, monkeypatch, tmp_path, state):
    removed = []
    monkeypatch.setattr(models, "MODELS_DIR", tmp_path)
    monkeypatch.setattr(models, "get_model", _slow_get_model)
    monkeypatch.setattr(models, "check_internet", lambda: None)
    monkeypatch.setattr(models, "remove_model", removed.append)
    monkeypatch.setattr(models, "dialog_download", lambda progress, model: None)
    monkeypatch.setattr(models, "close_dialog_download", lambda: None)
    monkeypatch.setattr(ui.navigate, "reload", lambda: None)

    alive = await _shut_down_while_running(models.download_model("tiny"), monkeypatch, state)
    assert not alive, "the worker survived the shutdown"
    assert removed == [], "the quit deleted the partial model"


def test_stop_buttons_use_stop_run():
    from aTrain.components.dialogs import download, process

    assert process.stop_run is stop_run
    assert download.stop_run is stop_run
