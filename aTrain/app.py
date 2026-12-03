import logging
import os
import sys
from pathlib import Path
from typing import Annotated, cast

from aTrain_core.event_log import (
    log_event,
    log_unhandled_exception,
    setup_event_log,
    without_url_queries,
)
from aTrain_core.globals import ATRAIN_DIR, FLATPAK, REQUIRED_MODELS
from aTrain_core.integrity import ModelIntegrityError
from aTrain_core.load_resources import get_model, model_is_complete, model_url
from typer import Option, Typer

from aTrain.utils.hosts import bind_host, host_check_applies, restrict_to_loopback_hosts
from aTrain.version import __version__

cli = Typer(help="CLI for aTrain.")


@cli.command()
def init():
    """Download all required model for aTrain."""
    setup_event_log()
    for model in REQUIRED_MODELS:
        if model_is_complete(model):
            # Already complete: get_model() fetches nothing, so there is nothing to log.
            get_model(model=model)
            continue
        log_event("model_download_started", model=model, url=model_url(model))
        try:
            get_model(model=model)
        except KeyboardInterrupt:
            log_event("model_download_stopped", model=model)
            raise
        except Exception as error:
            checksum = {"checksum": "failed"} if isinstance(error, ModelIntegrityError) else {}
            error_text = without_url_queries(f"{type(error).__name__}: {error}")
            log_event(
                "model_download_failed", logging.ERROR, model=model, error=error_text, **checksum
            )
            raise
        log_event("model_download_finished", model=model, checksum="ok")


@cli.command()
def start(
    native: Annotated[bool, Option(help="Run in a native window")] = True,
    show: Annotated[bool, Option(help="If no-native, open Browser tab.")] = True,
    host: Annotated[
        str | None,
        Option(help="Which IP to bind to (default: '127.0.0.1'; '0.0.0.0' serves on the network)."),
    ] = None,
    port: Annotated[
        int | None,
        Option(
            help="Which port to bind to  (default: 8080 in no-native mode, and an automatically determined open port in native mode)."
        ),
    ] = None,
    allow_any_host: Annotated[
        bool,
        Option(
            help="Turn off the host and origin check of a server bound to 127.0.0.1 or localhost (needed behind a reverse proxy on the same machine)."
        ),
    ] = False,
):
    """Start aTrain (requires GUI extras — install with `pip install 'aTrain[gui]'`)."""
    # Set up the log before the imports below, so that a crash in them is logged.
    setup_event_log()
    # Lazy imports: keep the GUI stack out of the import chain so headless
    # installs (no [gui] extras) can still run `aTrain init` and `aTrain --help`.
    try:
        from importlib.resources import files
        from unittest.mock import patch

        from platformdirs import user_config_path

        nicegui_storage_path = (
            user_config_path() / "aTrain" if FLATPAK else (ATRAIN_DIR / "settings")
        )
        with patch.dict(os.environ, NICEGUI_STORAGE_PATH=str(nicegui_storage_path)):
            from nicegui import app, run, ui
            from nicegui.error import error_content
            from nicegui.native import find_open_port

            from aTrain.pages import about, archive, faq, models, transcribe  # noqa
    except ImportError as e:
        log_unhandled_exception(e)
        sys.exit(
            f"Error: GUI extras missing — '{e.name}' is not installed.\n"
            "Install them with: pip install 'aTrain[gui]'"
        )
    except Exception as error:
        log_unhandled_exception(error)
        raise

    print("Running aTrain")

    def ui_run(native: bool, show: bool, host: str, port: int):
        # A worker pool forked from the running server stops all page updates
        # on Linux; the first download then never finishes in the UI. Windows
        # and macOS spawn anyway; Flatpak sets its start method in globals.py.
        if not FLATPAK:
            run.process_pool_start_method = "spawn"
        ui.run(
            native=native,
            # NiceGUI reloads by default, which fails when aTrain runs as a console
            # script. To restart on code changes, run aTrain under watchfiles
            # (see CONTRIBUTING.md).
            reload=False,
            title="aTrain",
            favicon=cast(Path, files("aTrain") / "static" / "favicon.ico"),
            window_size=(1280, 720) if native else None,
            show=show,
            host=host,
            port=port,
        )

    # Without --host, aTrain binds to 127.0.0.1 in both modes. Pass --host, for
    # example 0.0.0.0, to serve on the network (#300).
    host = bind_host(host)
    if host_check_applies(host, allow_any_host):
        restrict_to_loopback_hosts()

    app.on_shutdown(lambda: log_event("server_stopped"))
    app.on_exception(log_unhandled_exception)
    # Without a handler of its own, NiceGUI shows its 500 page for an error while
    # building a page and does not call the hook above. Show the same page and log it.
    app.on_page_exception(lambda error: error_content(500, error))

    try:
        # Without --port, ui.run would pick the port by this rule. It is picked here,
        # so that the log names it.
        port = port or (find_open_port() if native else 8080)
        # The server binds the port after this event. If the start fails,
        # server_failed follows.
        log_event(
            "server_starting",
            version=__version__,
            native=native,
            host=host,
            port=port,
            allow_any_host=allow_any_host,
        )
        ui_run(native, show, host, port)
    except SystemExit as error:
        # uvicorn and NiceGUI end a failed start, a taken port for example, with
        # sys.exit(1). The reason goes only to stderr.
        if error.code not in (None, 0):
            log_event("server_failed", logging.ERROR, exit_code=error.code)
        raise
    except Exception as error:
        # An exception here ends aTrain. The Windows build has no console, so the
        # event log is the only place that records it.
        log_unhandled_exception(error)
        raise
