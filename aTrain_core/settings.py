import json
import os
from dataclasses import dataclass, field
from enum import StrEnum, auto
from importlib.resources import files
from multiprocessing.managers import DictProxy
from pathlib import Path

from .load_resources import load_model_config_file


class Device(StrEnum):
    CPU = auto()
    GPU = auto()


class ComputeType(StrEnum):
    INT8 = auto()
    FLOAT16 = auto()
    FLOAT32 = auto()


@dataclass(frozen=True, slots=True)
class ModelKey:
    """What decides which Whisper model is loaded. Jobs with the same key share one model."""

    model: str
    device: Device
    compute_type: ComputeType
    cpu_threads: int  # 0 for GPU, so GPU keys group together


@dataclass
class Settings:
    file: Path
    file_id: str
    file_name: str
    model: str
    language: str
    speaker_detection: bool
    speaker_count: int | None
    device: Device
    compute_type: ComputeType
    timestamp: str
    temperature: float | None
    initial_prompt: str | None = None
    progress: dict | DictProxy = field(default_factory=dict)
    cpu_threads: int = 0

    def __post_init__(self):
        # GPU work gets these settings in a spawned child process, so they must be
        # picklable. Path() rejects open file objects with a TypeError.
        self.file = Path(self.file)


def check_inputs_transcribe(file, model, language, device):
    """Check the validity of inputs for the transcription process."""

    if not check_file(file):
        raise ValueError("Incorrect input. Please check file, model and language.")
    validate_job_settings(model, language, device)


def validate_job_settings(model, language, device):
    """Check the settings of a transcription before anything is loaded or created.
    Also rejects auto-detect for models with a fixed language list, such as CrisperWhisper."""

    model_correct = check_model(model, language)
    language_correct = check_language(language)
    check_device(device)
    if not (model_correct and language_correct):
        raise ValueError("Incorrect input. Please check file, model and language.")


def load_formats() -> list:
    formats_json_path = str(files("aTrain_core.data").joinpath("formats.json"))
    with open(formats_json_path) as f:
        file_formats: list = json.load(f)
    return file_formats


def allowed_extensions() -> set[str]:
    """The file extensions that can be transcribed, in lower case."""
    return {extension.lower() for extension in load_formats()}


def check_file(filename):
    """Check if the provided file is in a correct format for transcription."""
    return str(os.path.splitext(filename)[-1]).lower() in allowed_extensions()


def check_device(device):
    if device == Device.GPU:
        from torch import cuda

        cuda_available = cuda.is_available()
        if cuda_available:
            return device
        raise ValueError("GPU is not available. Please choose CPU instead.")


def check_model(model, language):
    """Check if the provided model and language are valid for transcription."""

    all_model_configs = load_model_config_file()
    all_models = set(all_model_configs.keys())
    all_models.discard("speaker-detection")
    all_models.discard("diarize")

    model_available = model in all_models

    if not model_available:
        raise ValueError(
            f"Model {model} is not available. These are the available models: {all_models}"
        )

    model_config: dict = all_model_configs[model]

    if "languages" in model_config:
        model_languages: list = model_config["languages"]
    else:
        model_languages = load_languages().keys()

    if language not in model_languages:
        raise ValueError(
            f"Language input wrong or unspecified. This model is only available in {model_languages} and has to be specified."
        )

    return model_available


def load_languages() -> dict:
    languages_json_path = str(files("aTrain_core.data").joinpath("languages.json"))
    with open(languages_json_path) as f:
        languages = json.load(f)
    return languages


def check_language(language):
    """Check if the provided language is supported for transcription."""
    languages_json = load_languages()
    correct_languages = languages_json.keys()
    return language in correct_languages
