import asyncio
import traceback
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TypedDict, cast

from aTrain.components.dialogs.error import dialog_error
from aTrain.components.dialogs.finished import dialog_finished
from aTrain.components.dialogs.process import close_dialog_process, dialog_process
from aTrain.utils.archive import delete_transcription
from aTrain.utils.keep_awake import keep_awake
from aTrain.utils.models import read_transcription_models
from aTrain_core.globals import REQUIRED_MODELS
from aTrain_core.settings import ComputeType, Device, Settings, check_inputs_transcribe
from aTrain_core.watchdog import watched_manager
from nicegui import ElementFilter, app, events, run, ui
from nicegui.run import SubprocessException
from nicegui.run import setup as setup_process_pool
from nicegui.slot import Slot


class State(TypedDict):
    model: str
    language: str
    speaker_detection: bool
    speaker_count: float | None
    GPU: bool
    compute_type: str
    temperature_override: float | None
    initial_prompt: str | None
    cpu_threads: int


@dataclass(slots=True)
class UploadPayload:
    """Platform-neutral description of the file to transcribe.

    Two callers feed the same pipeline: the browser upload on Windows/macOS
    (a NiceGUI `UploadEventArguments`) and the native file picker on
    Linux/Flatpak (a path on disk). Normalising both into this type keeps
    NiceGUI's event class out of the transcription code, so an upload-API
    change like 2.x `.name`/`.content` -> 3.x `.file` can only ever break the
    one adapter below instead of silently breaking one of the two platforms.
    """

    name: str
    upload: ui.upload.FileUpload | None = None
    path: Path | None = None

    async def materialise(self, directory: Path, filename: str) -> Path:
        """Return a path the engine can read, staging the upload if needed."""
        if self.path is not None:
            return self.path  # already on disk - no copy, the picker gave us a real file
        if self.upload is None:
            raise ValueError(f"No file to transcribe: {self.name!r} has neither upload nor path")
        target = directory / filename
        await self.upload.save(target)
        return target


async def start_transcription(file: events.UploadEventArguments):
    """NiceGUI `on_upload` handler (browser upload path)."""
    await run_pipeline(UploadPayload(name=file.file.name, upload=file.file))


async def start_transcription_from_path(path: Path, name: str):
    """Entry point for the native file picker (Linux/Flatpak path)."""
    await run_pipeline(UploadPayload(name=name, path=path))


async def run_pipeline(payload: UploadPayload):
    # Lazy import for improved startup speed
    from aTrain_core.transcribe import prepare_transcription, transcribe

    file_id: str | None = None
    with watched_manager() as manager, TemporaryDirectory() as tmp_dir:
        progress = manager.dict({"task": "Prepare", "current": 0, "total": 999999})
        dialog_process(progress)
        # Snapshot rather than read live: the page re-renders while the upload is
        # staged, and `get_model_options` resets `model` to None whenever no model
        # is on disk yet. Reading through to the live storage would also let a user
        # switching the model mid-upload retarget a run that is already under way.
        state = cast(State, dict(app.storage.general))
        # Model and language use one-way bindings (#410), so another open tab
        # can update shared storage without changing what this tab displays.
        # Read both selections from the initiating page when triggered from UI.
        empty_model_selector = False
        if Slot.get_stack():
            for select in ElementFilter(marker="select_model", kind=ui.select):
                state["model"] = select.value
                empty_model_selector = not select.options
            for select in ElementFilter(marker="select_language", kind=ui.select):
                state["language"] = select.value
        try:
            device = Device.GPU if state.get("GPU") else Device.CPU
            # Only an empty selector on a fresh install should trigger the engine's
            # automatic download. Never re-download a removed model from a stale tab.
            model = state.get("model")
            if model is None and empty_model_selector:
                if read_transcription_models():
                    raise ValueError("The available models have changed. Please reload the page.")
                state["model"] = REQUIRED_MODELS[1]
                state["language"] = "auto-detect"
            elif model is not None and model not in read_transcription_models():
                raise ValueError(f"Model '{model}' is no longer installed. Please reload the page.")
            # Validate first: it needs nothing but the name and the settings, and
            # rejecting a wrong model or language should not cost a directory and
            # a full copy of the upload beforehand.
            check_inputs_transcribe(payload.name, state.get("model"), state.get("language"), device)
            safe_file, file_id, timestamp = prepare_transcription(Path(payload.name))
            source = await payload.materialise(Path(tmp_dir), safe_file.name)
            settings = Settings(
                file=source,
                file_id=file_id,
                file_name=payload.name,
                model=state.get("model"),
                language=state.get("language"),
                speaker_detection=state.get("speaker_detection"),
                speaker_count=int(state.get("speaker_count") or 0) or None,
                device=device,
                compute_type=ComputeType(state.get("compute_type")),
                timestamp=timestamp,
                temperature=state.get("temperature_override"),
                initial_prompt=state.get("initial_prompt") or None,
                cpu_threads=int(state.get("cpu_threads", 0)) or 0,
                progress=progress,
            )
            # transcribe() returns the file id. None means it never ran: a stop while
            # no worker ran (e.g. during the upload) or the server shuts down. NiceGUI 4
            # raises CancelledError instead. Both end in the stop branch below.
            with keep_awake():
                result = await run.cpu_bound(transcribe, settings=settings)
            if result is None:
                raise asyncio.CancelledError()
            close_dialog_process()
            dialog_finished(file_id)

        except (BrokenProcessPool, asyncio.CancelledError):
            # CancelledError is a BaseException, so the handlers below never see it.
            # On quit NiceGUI cancels this handler and kills the worker afterwards in
            # run.tear_down(). Leave the half-finished run and the pools to that.
            if not app.is_started:
                return
            if file_id is not None:
                delete_transcription(file_id)
            setup_process_pool()
            close_dialog_process()
            ui.navigate.reload()

        except SubprocessException as e:
            close_dialog_process()
            dialog_error(error=e.original_message, traceback=e.original_traceback)

        except Exception as e:
            close_dialog_process()
            dialog_error(error=str(e), traceback=traceback.format_exc())
