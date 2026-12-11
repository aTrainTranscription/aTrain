import asyncio
import logging
import os
import traceback
from concurrent.futures.process import BrokenProcessPool

from aTrain.components.dialogs.download import close_dialog_download, dialog_download
from aTrain.components.dialogs.error import dialog_error
from aTrain.utils.keep_awake import keep_awake
from aTrain_core.event_log import log_event, without_url_queries
from aTrain_core.globals import MODELS_DIR, REQUIRED_MODELS, REQUIRED_MODELS_DIR, is_packaged_model
from aTrain_core.integrity import find_missing_files
from aTrain_core.load_resources import (
    get_model,
    load_model_config_file,
    model_is_complete,
    model_url,
    remove_model,
)
from aTrain_core.settings import load_languages
from aTrain_core.watchdog import watched_manager
from huggingface_hub.utils import get_session
from nicegui import app, run, ui
from nicegui.run import SubprocessException
from nicegui.run import setup as setup_process_pool


def read_downloaded_models() -> list:
    # The two dirs coincide when REQUIRED_MODELS_DIR falls back to MODELS_DIR
    # (no bundled models); dedupe so models aren't listed twice.
    models_config = load_model_config_file()
    directories_to_search = list(dict.fromkeys([MODELS_DIR, REQUIRED_MODELS_DIR]))
    all_downloaded_models = []

    for directory in directories_to_search:
        os.makedirs(directory, exist_ok=True)
        all_file_directories = [
            dir_entry.name for dir_entry in os.scandir(directory) if dir_entry.is_dir()
        ]
        all_file_directories.sort(reverse=True)

        for directory_name in all_file_directories:
            # The engine reads required models from the package when bundled.
            # An older download must neither duplicate nor mask that copy.
            if (
                directory == MODELS_DIR
                and directory_name in REQUIRED_MODELS
                and is_packaged_model(directory_name)
            ):
                continue
            # A model counts as downloaded when find_missing_files() reports no
            # missing file for its manifest in models.json. The check also covers
            # files in subfolders (speaker-detection). get_model() runs the same
            # check before every use.
            manifest = models_config.get(directory_name, {}).get("files")
            if manifest and not find_missing_files(directory / directory_name, manifest):
                all_downloaded_models.append(directory_name)

    return all_downloaded_models


def read_transcription_models() -> list:
    # Models of the pyannote backend (speaker-detection) are listed on the Models
    # page but cannot transcribe.
    models_config = load_model_config_file()
    return [
        model
        for model in read_downloaded_models()
        if models_config[model].get("backend") != "pyannote"
    ]


def read_model_metadata() -> list:
    model_metadata = load_model_config_file()
    all_models = list(model_metadata.keys())
    downloaded_models = read_downloaded_models()
    all_models_metadata = []

    for model in all_models:
        model_info = {
            "model": model,
            "display_name": model_metadata[model].get("display_name", model),
            "group": model_metadata[model].get("group", "All others"),
            "size": model_metadata[model]["repo_size_human"],
            "downloaded": model in downloaded_models,
            # Only Hugging Face for now; an internal source (#322) goes here and
            # into model_url(), which the event log uses.
            "source": "Hugging Face",
            "source_url": (
                f"https://huggingface.co/{model_metadata[model]['repo_id']}"
                f"/tree/{model_metadata[model]['revision']}"
            ),
        }
        if info := model_metadata[model].get("info"):
            model_info["info"] = info
        all_models_metadata.append(model_info)

    all_models_metadata = sorted(all_models_metadata, key=lambda x: x["downloaded"], reverse=True)

    return all_models_metadata


def model_languages(model: str) -> dict:
    languages_dict = load_languages()
    all_models_configs = load_model_config_file()
    model_config: dict = all_models_configs[model]
    if "languages" in model_config.keys():
        languages: list = model_config["languages"]
        languages_dict = {language: languages_dict[language] for language in languages}
    return languages_dict


async def download_model(model: str):
    # On failure, remove only a folder this download created and leave one that
    # was there before, such as a model copied by hand (#334). get_model() itself
    # discards a folder that fails its checksums after a download.
    existed = (MODELS_DIR / model).exists()
    # True from model_download_started until the end of that download is logged.
    download_open = False
    with watched_manager() as manager:
        progress = manager.dict({"current": 0, "total": 999999})
        dialog_download(progress, model)
        try:
            # get_model() fetches nothing for a model that is already complete.
            if not model_is_complete(model):
                log_event("model_download_started", model=model, url=model_url(model))
                download_open = True
            check_internet()
            # See run_pipeline: None or CancelledError means get_model() never ran.
            with keep_awake():
                result = await run.cpu_bound(get_model, model=model, progress=progress)
            if result is None:
                raise asyncio.CancelledError()
            if download_open:
                download_open = False
                log_event("model_download_finished", model=model, checksum="ok")
            close_dialog_download()
            ui.navigate.reload()

        except (BrokenProcessPool, asyncio.CancelledError):
            # Logged before the return below, so that a quit during a download also gets
            # its end event.
            if download_open:
                log_event("model_download_stopped", model=model)
            # See run_pipeline: on quit, run.tear_down() kills the worker after this.
            if not app.is_started:
                return
            if not existed:
                remove_model(model)
            setup_process_pool()
            close_dialog_download()
            ui.navigate.reload()

        except SubprocessException as e:
            if download_open:
                checksum = (
                    {"checksum": "failed"} if e.original_type == "ModelIntegrityError" else {}
                )
                error = without_url_queries(f"{e.original_type}: {e.original_message}")
                log_event(
                    "model_download_failed", logging.ERROR, model=model, error=error, **checksum
                )
            if not existed:
                remove_model(model)
            close_dialog_download()
            dialog_error(error=e.original_message, traceback=e.original_traceback)

        except Exception as e:
            if download_open:
                error = without_url_queries(f"{type(e).__name__}: {e}")
                log_event("model_download_failed", logging.ERROR, model=model, error=error)
            if not existed:
                remove_model(model)
            close_dialog_download()
            dialog_error(str(e), traceback.format_exc())


def check_internet() -> None:
    """A function to check whether the user is connected to the internet."""
    try:
        get_session().head("https://huggingface.co", timeout=10)
    except Exception as e:
        raise ConnectionError(
            f"We cannot reach Hugging Face ({e}). Most likely you are not connected to the internet."
        )
