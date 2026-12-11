"""Which events `aTrain start`, `aTrain init` and a model download log (#339).

No server and no worker runs and no model is fetched, but the modules import
nicegui, so these live in tests/ui. ui.run, the dialogs and the worker pool are
stubs. log_event is replaced by a recorder, except in the last test, which reads a
real log file.
"""

import asyncio
import sys
from concurrent.futures.process import BrokenProcessPool
from logging.handlers import RotatingFileHandler
from unittest.mock import Mock

import aTrain.app as atrain_cli
import nicegui.native
import pytest
from aTrain.utils import models
from aTrain.version import __version__
from aTrain_core import event_log
from aTrain_core.integrity import ModelIntegrityError
from nicegui import app, run, ui
from nicegui.app.app import State
from nicegui.run import SubprocessException

URL = "https://huggingface.co/org/m/tree/abc"
SIGNED_URL = "https://cdn.example/xorbs/abc?Policy=p&Signature=s"
DOWNLOAD_STARTED = ("model_download_started", {"model": "m", "url": URL})
DOWNLOAD_STOPPED = ("model_download_stopped", {"model": "m"})


def _recorder(recorded):
    def record(event, level=None, **fields):
        recorded.append((event, fields))

    return record


@pytest.fixture
def no_server(monkeypatch):
    """`aTrain start` without a server."""
    # The host check adds a middleware to the global app. The stub keeps it out of
    # the other tests.
    monkeypatch.setattr(atrain_cli, "restrict_to_loopback_hosts", Mock())
    monkeypatch.setattr(ui, "run", Mock())
    # start() sets the pool's start method; keep that from leaking into other tests.
    monkeypatch.setattr(run, "process_pool_start_method", run.process_pool_start_method)


@pytest.fixture
def cli_events(monkeypatch, no_server):
    """`aTrain start` without a log file and without the hooks on the app."""
    recorded = []
    monkeypatch.setattr(atrain_cli, "setup_event_log", Mock())
    monkeypatch.setattr(atrain_cli, "log_event", _recorder(recorded))
    monkeypatch.setattr(
        atrain_cli,
        "log_unhandled_exception",
        lambda error: recorded.append(("unhandled_exception", {"error": str(error)})),
    )
    monkeypatch.setattr(app, "on_shutdown", Mock())
    monkeypatch.setattr(app, "on_exception", Mock())
    monkeypatch.setattr(app, "on_page_exception", Mock())
    # start() imports the page modules. If they stayed in sys.modules, the user tests
    # that follow would reuse them and their routes would be missing (see
    # tests/ui/main.py).
    monkeypatch.setitem(sys.modules, "aTrain.pages", Mock())
    return recorded


@pytest.fixture
def log_file(tmp_path, monkeypatch):
    """`aTrain start` writes its log to a temp folder."""
    monkeypatch.setattr(atrain_cli, "setup_event_log", lambda: event_log.setup_event_log(tmp_path))
    yield tmp_path / event_log.EVENT_LOG_FILENAME
    for handler in list(event_log.logger.handlers):
        if isinstance(handler, RotatingFileHandler):
            event_log.logger.removeHandler(handler)
            handler.close()


def _start(**options):
    defaults = {"native": False, "show": False, "host": None, "port": 8100}
    atrain_cli.start(**{**defaults, **options})


def test_start_logs_the_server_and_registers_the_hooks(cli_events):
    _start()

    assert cli_events == [
        (
            "server_starting",
            {
                "version": __version__,
                "native": False,
                "host": "127.0.0.1",
                "port": 8100,
                "allow_any_host": False,
            },
        )
    ]
    atrain_cli.setup_event_log.assert_called_once()
    app.on_exception.assert_called_once_with(atrain_cli.log_unhandled_exception)
    on_stop = app.on_shutdown.call_args.args[0]
    on_stop()
    assert cli_events[-1] == ("server_stopped", {})


def test_start_logs_a_switched_off_host_check(cli_events):
    _start(host="localhost", allow_any_host=True)

    assert cli_events[0][1]["host"] == "localhost"
    assert cli_events[0][1]["allow_any_host"] is True
    atrain_cli.restrict_to_loopback_hosts.assert_not_called()


@pytest.mark.parametrize(("native", "picked"), [(False, 8080), (True, 8123)])
def test_start_logs_the_port_it_picks(cli_events, monkeypatch, native, picked):
    """Without --port the log still names the port, the one ui.run would pick."""
    monkeypatch.setattr(nicegui.native, "find_open_port", lambda: 8123)

    _start(native=native, port=None)

    assert cli_events[0][1]["port"] == picked
    assert ui.run.call_args.kwargs["port"] == picked


def test_a_failed_port_search_is_logged(cli_events, monkeypatch):
    def no_port():
        raise OSError("No open port found")

    monkeypatch.setattr(nicegui.native, "find_open_port", no_port)

    with pytest.raises(OSError):
        _start(native=True, port=None)

    assert cli_events == [("unhandled_exception", {"error": "No open port found"})]


def test_a_missing_package_is_logged(cli_events, monkeypatch):
    """The log is set up before the imports, so a build that lacks a package shows it."""
    monkeypatch.setitem(sys.modules, "nicegui.native", None)

    with pytest.raises(SystemExit, match="GUI extras missing"):
        _start()

    atrain_cli.setup_event_log.assert_called_once()
    assert [event for event, _ in cli_events] == ["unhandled_exception"]


def test_a_crash_while_importing_a_page_is_logged(cli_events, monkeypatch):
    class BrokenPages:
        def __getattr__(self, name):
            raise RuntimeError("broken page")

    monkeypatch.setitem(sys.modules, "aTrain.pages", BrokenPages())

    with pytest.raises(RuntimeError):
        _start()

    assert cli_events == [("unhandled_exception", {"error": "broken page"})]


def test_a_crash_at_startup_is_logged(cli_events, monkeypatch):
    """The Windows build has no console, so the log is the only trace of it."""
    monkeypatch.setattr(ui, "run", Mock(side_effect=RuntimeError("cannot bind")))

    with pytest.raises(RuntimeError):
        _start()

    assert cli_events[-1] == ("unhandled_exception", {"error": "cannot bind"})


def test_a_failed_start_is_logged(cli_events, monkeypatch):
    """uvicorn ends a start on a taken port with sys.exit(1). SystemExit is not an Exception."""
    monkeypatch.setattr(ui, "run", Mock(side_effect=SystemExit(1)))

    with pytest.raises(SystemExit):
        _start()

    assert cli_events[-1] == ("server_failed", {"exit_code": 1})


def test_a_clean_exit_is_not_a_failure(cli_events, monkeypatch):
    monkeypatch.setattr(ui, "run", Mock(side_effect=SystemExit(0)))

    with pytest.raises(SystemExit):
        _start()

    assert "server_failed" not in [event for event, _ in cli_events]


async def _works(func, *args, **kwargs):
    return "done"


async def _stopped(func, *args, **kwargs):
    raise BrokenProcessPool()  # the dialog's stop button breaks a running worker


async def _not_run(func, *args, **kwargs):
    return None  # NiceGUI 3 with the pool shut down, at server shutdown or after a cancel


async def _cancelled(func, *args, **kwargs):
    raise asyncio.CancelledError()  # NiceGUI 4 in the same cases


async def _fails(func, *args, **kwargs):
    raise SubprocessException("OSError", "connection reset", "")


async def _bad_checksum(func, *args, **kwargs):
    raise SubprocessException("ModelIntegrityError", "does not match its checksums", "")


async def _connection_lost(func, *args, **kwargs):
    # The Hub's Xet client names the signed URL it could not reach.
    raise SubprocessException("RuntimeError", f"error sending request for url ({SIGNED_URL})", "")


@pytest.fixture
def events(monkeypatch):
    recorded = []
    monkeypatch.setattr(models, "log_event", _recorder(recorded))
    return recorded


@pytest.fixture
def download_stubs(monkeypatch, events):
    for name in (
        "dialog_download",
        "close_dialog_download",
        "dialog_error",
        "setup_process_pool",
        "remove_model",
    ):
        monkeypatch.setattr(models, name, Mock())
    monkeypatch.setattr(models, "check_internet", lambda: None)
    monkeypatch.setattr(models, "model_is_complete", lambda model: False)
    monkeypatch.setattr(models, "model_url", lambda model: URL)
    monkeypatch.setattr(ui.navigate, "reload", Mock())
    # download_model() returns early from a stop while the app is not up.
    monkeypatch.setattr(app, "_state", State.STARTED)


@pytest.mark.parametrize(
    ("cpu_bound", "last_event"),
    [
        pytest.param(
            _works, ("model_download_finished", {"model": "m", "checksum": "ok"}), id="ok"
        ),
        pytest.param(_stopped, DOWNLOAD_STOPPED, id="stop"),
        pytest.param(_not_run, DOWNLOAD_STOPPED, id="not-run"),
        pytest.param(_cancelled, DOWNLOAD_STOPPED, id="cancelled"),
        pytest.param(
            _fails,
            ("model_download_failed", {"model": "m", "error": "OSError: connection reset"}),
            id="error",
        ),
        pytest.param(
            _bad_checksum,
            (
                "model_download_failed",
                {
                    "model": "m",
                    "error": "ModelIntegrityError: does not match its checksums",
                    "checksum": "failed",
                },
            ),
            id="checksum",
        ),
        pytest.param(
            _connection_lost,
            (
                "model_download_failed",
                {
                    "model": "m",
                    "error": "RuntimeError: error sending request for url (https://cdn.example/xorbs/abc)",
                },
            ),
            id="signed-url",
        ),
    ],
)
async def test_a_download_logs_its_start_and_its_end(
    download_stubs, events, monkeypatch, cpu_bound, last_event
):
    monkeypatch.setattr(run, "cpu_bound", cpu_bound)

    await models.download_model("m")

    assert events == [DOWNLOAD_STARTED, last_event]


@pytest.mark.parametrize("state", [State.STOPPING, State.STOPPED])
async def test_a_quit_during_a_download_logs_its_stop(download_stubs, events, monkeypatch, state):
    """download_model() returns early on a quit. The stop is logged before that."""
    monkeypatch.setattr(app, "_state", state)
    monkeypatch.setattr(run, "cpu_bound", _not_run)

    await models.download_model("m")

    assert events == [DOWNLOAD_STARTED, DOWNLOAD_STOPPED]
    models.close_dialog_download.assert_not_called()


async def test_a_failed_connectivity_check_is_a_failed_download(
    download_stubs, events, monkeypatch
):
    def offline():
        raise ConnectionError("We cannot reach Hugging Face")

    monkeypatch.setattr(models, "check_internet", offline)

    await models.download_model("m")

    assert events[-1] == (
        "model_download_failed",
        {"model": "m", "error": "ConnectionError: We cannot reach Hugging Face"},
    )


async def test_a_complete_model_logs_no_download_at_all(download_stubs, events, monkeypatch):
    """A failed connectivity check for a model that is already complete is no failed download."""

    def offline():
        raise ConnectionError("We cannot reach Hugging Face")

    monkeypatch.setattr(models, "model_is_complete", lambda model: True)
    monkeypatch.setattr(models, "check_internet", offline)

    await models.download_model("m")

    assert events == []


async def test_a_failing_dialog_adds_no_second_end_to_a_download(
    download_stubs, events, monkeypatch
):
    monkeypatch.setattr(run, "cpu_bound", _works)
    monkeypatch.setattr(
        models, "close_dialog_download", Mock(side_effect=[RuntimeError("page is gone"), None])
    )

    await models.download_model("m")

    assert events == [
        DOWNLOAD_STARTED,
        ("model_download_finished", {"model": "m", "checksum": "ok"}),
    ]


async def test_a_complete_folder_is_not_reported_as_a_download(download_stubs, events, monkeypatch):
    """get_model() returns at once for a complete folder.

    Nothing is downloaded and no checksum is verified.
    """
    monkeypatch.setattr(run, "cpu_bound", _works)
    monkeypatch.setattr(models, "model_is_complete", lambda model: True)

    await models.download_model("m")

    assert events == []


@pytest.fixture
def init_events(cli_events, monkeypatch):
    monkeypatch.setattr(atrain_cli, "REQUIRED_MODELS", ["m", "on-disk"])
    monkeypatch.setattr(atrain_cli, "model_is_complete", lambda model: model == "on-disk")
    monkeypatch.setattr(atrain_cli, "model_url", lambda model: URL)
    return cli_events


def test_init_logs_its_downloads(init_events, monkeypatch):
    """The Flatpak runs `aTrain init` on its first start to fetch the required models."""
    monkeypatch.setattr(atrain_cli, "get_model", lambda model: "path")

    atrain_cli.init()

    atrain_cli.setup_event_log.assert_called_once()
    assert init_events == [
        DOWNLOAD_STARTED,
        ("model_download_finished", {"model": "m", "checksum": "ok"}),
    ]


def test_init_logs_a_download_stopped_with_ctrl_c(init_events, monkeypatch):
    monkeypatch.setattr(atrain_cli, "get_model", Mock(side_effect=KeyboardInterrupt()))

    with pytest.raises(KeyboardInterrupt):
        atrain_cli.init()

    assert init_events == [DOWNLOAD_STARTED, DOWNLOAD_STOPPED]


def test_init_logs_a_lost_connection_without_the_signed_url(init_events, monkeypatch):
    def connection_lost(model):
        raise RuntimeError(f"error sending request for url ({SIGNED_URL})")

    monkeypatch.setattr(atrain_cli, "get_model", connection_lost)

    with pytest.raises(RuntimeError):
        atrain_cli.init()

    assert init_events[-1] == (
        "model_download_failed",
        {
            "model": "m",
            "error": "RuntimeError: error sending request for url (https://cdn.example/xorbs/abc)",
        },
    )


def test_init_logs_a_failed_checksum(init_events, monkeypatch):
    def mismatch(model):
        raise ModelIntegrityError("does not match its checksums")

    monkeypatch.setattr(atrain_cli, "get_model", mismatch)

    with pytest.raises(ModelIntegrityError):
        atrain_cli.init()

    assert init_events[-1] == (
        "model_download_failed",
        {
            "model": "m",
            "error": "ModelIntegrityError: does not match its checksums",
            "checksum": "failed",
        },
    )


async def test_an_error_while_building_a_page_is_logged_once(user, log_file, no_server, caplog):
    """Without a page exception handler NiceGUI shows its 500 page and skips the hook."""
    _start()

    @ui.page("/broken")
    def broken():
        raise RuntimeError("page failed")

    response = await user.http_client.get("/broken")

    assert response.status_code == 500
    assert "Server error" in response.text
    log = log_file.read_text(encoding="utf-8")
    assert log.count("ERROR unhandled_exception error='page failed'") == 1, log
    caplog.clear()  # the user fixture fails a test that logged an error
