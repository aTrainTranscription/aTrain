import math
import os
import shutil
import subprocess  # nosec B404 — used only with a static argv, never a shell
import sys
import zipfile
from datetime import date
from importlib.resources import files

import yaml
from aTrain_core.globals import METADATA_FILENAME, TRANSCRIPT_DIR
from showinfm import show_in_file_manager


def read_archive() -> list:
    """A function that reads all past transcriptions still located in the archive."""
    all_directories = read_directories()
    all_metadata = read_all_metadata(all_directories)
    return all_metadata


def read_directories() -> list:
    """A function that returns a list of all directories in the archive folder"""
    os.makedirs(TRANSCRIPT_DIR, exist_ok=True)
    directories = [directory.name for directory in os.scandir(TRANSCRIPT_DIR) if directory.is_dir()]
    directories.sort(reverse=True)
    return directories


def read_all_metadata(all_directories) -> list:
    """A function that returns all available metadata from past transcriptions"""
    all_metadata = []
    for directory in all_directories:
        metadata_file_path = os.path.join(TRANSCRIPT_DIR, directory, METADATA_FILENAME)
        if os.path.isfile(metadata_file_path):
            metadata = read_metadata_file(metadata_file_path, directory)
        else:
            metadata = read_metadata_from_dir_name(directory)
        all_metadata.append(metadata)
    return all_metadata


def read_metadata_file(metadata_file_path, directory) -> dict:
    """A function that reads the content of a metadata file for a given transcription."""
    fallback = read_metadata_from_dir_name(directory)
    try:
        with open(metadata_file_path, encoding="utf-8") as metadata_file:
            loaded = yaml.safe_load(metadata_file)
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return fallback
    if not isinstance(loaded, dict):
        return fallback
    metadata = {**fallback, **loaded, "file_id": directory}
    for key in ("filename", "timestamp"):
        metadata[key] = _coerce_metadata_text(loaded.get(key), fallback[key])
    return metadata


def _coerce_metadata_text(value, default: str) -> str:
    if isinstance(value, str):
        return value if value.strip() else default
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, date)):
        return str(value)
    if isinstance(value, float) and math.isfinite(value):
        return str(value)
    return default


def read_metadata_from_dir_name(directory) -> dict:
    """A function that extracts metadata from the directory name in the archive."""
    metadata = {
        "file_id": directory,
        "filename": directory[20:] if len(directory) > 20 else "-",
        "timestamp": directory[:20] if len(directory) >= 20 else "-",
    }
    return metadata


def delete_transcription(file_id) -> None:
    """A function that deletes a past transcription form the archive."""
    file_id = "" if file_id == "all" else file_id
    directory = os.path.join(TRANSCRIPT_DIR, file_id)
    directory_zip = f"{directory}.zip"
    if os.path.exists(directory):
        shutil.rmtree(directory)
    if os.path.exists(directory_zip):
        os.remove(directory_zip)
    if not os.path.exists(TRANSCRIPT_DIR):
        os.makedirs(TRANSCRIPT_DIR, exist_ok=True)


def open_file_directory(file_id) -> None:
    """A function that opens the output from a past transcription in the file explorer."""
    file_id = "" if file_id == "all" else file_id
    directory = os.path.join(TRANSCRIPT_DIR, file_id)
    if os.path.exists(directory):
        if sys.platform.startswith("linux"):
            subprocess.run(["xdg-open", directory], check=False)  # nosec B603 B607 — fixed argv, no shell, no user input
        else:
            show_in_file_manager(directory)


def download_file_directory(file_id) -> None:
    """A function that zips a past transcription and lets the client download it."""
    from nicegui import ui

    file_id = "" if file_id == "all" else file_id
    directory = os.path.join(TRANSCRIPT_DIR, file_id)
    if os.path.exists(directory):
        directory_zip = f"{directory}.zip"
        if not os.path.exists(directory_zip):
            # from https://stackabuse.com/creating-a-zip-archive-of-a-directory-in-python/
            with zipfile.ZipFile(directory_zip, "w") as zipf:
                for root, _dirs, files in os.walk(directory):
                    for file in files:
                        zipf.write(
                            os.path.join(root, file),
                            os.path.relpath(os.path.join(root, file), TRANSCRIPT_DIR),
                        )

        ui.download.file(os.path.join(directory, directory_zip))


def load_faqs() -> list[dict]:
    """A function that reads the content of the faq file."""
    faq_path = str(files("aTrain.static").joinpath("faq.yaml"))
    with open(faq_path, encoding="utf-8") as faq_file:
        faqs: list[dict] = yaml.safe_load(faq_file)
    return faqs


def check_access(path: str) -> bool:
    """Check if the application has access to the given path."""
    try:
        # Check if the directory exists and is readable
        if os.path.isdir(path):
            return len(os.listdir(path)) >= 0
        with open(path) as f:
            f.read()
        return True
    except PermissionError:
        return False
    except FileNotFoundError:
        return False
