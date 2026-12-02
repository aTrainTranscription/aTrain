import shutil
import traceback
from pathlib import Path

from aTrain.components.dialogs.error import dialog_error
from aTrain_core.settings import Device, validate_job_settings
from nicegui import app, ui


async def stage_upload(file: ui.upload.FileUpload) -> Path:
    """Save a browser file in the input/ folder of its future job, queue/jobs/<id>/input/,
    so it is a path like any picked file."""
    from aTrain.utils.queue_ui import get_queue_service

    store = (await get_queue_service()).store
    name = Path(file.name).name
    name = name if name not in ("", "..") else "upload"
    job_dir = store.job_dir(store.new_job_id(name))
    path = job_dir / "input" / name
    path.parent.mkdir()
    try:
        await file.save(path)
    except BaseException:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise
    return path


def job_id_of(store, path: Path) -> str:
    """The job id of a staged upload (queue/jobs/<id>/input/<name>), else a new one."""
    if path.parent.parent.parent == store.jobs_root:
        return path.parent.parent.name
    return store.new_job_id(path.name)


async def start_paths(paths: list[Path], export_dir: Path | None = None) -> bool:
    """Add one job per file; the queue below the settings shows their progress. Returns
    whether they were added."""
    from aTrain.utils.queue_ui import LOCKED_TEXT, build_spec_from_state, get_queue_service
    from aTrain_core.jobs import QueueLockedError

    # Snapshot rather than read live: `get_model_options` resets `model` to None whenever
    # no model is on disk yet.
    state = dict(app.storage.general)
    try:
        device = Device.GPU if state.get("GPU") else Device.CPU
        validate_job_settings(state.get("model"), state.get("language"), device)
        service = await get_queue_service()
        specs = [
            build_spec_from_state(
                state,
                job_id=job_id_of(service.store, path),
                source=path,
                display_name=path.name,
                export_dir=export_dir,
            )
            for path in paths
        ]
        service.enqueue(specs)
    except QueueLockedError:
        ui.notify(LOCKED_TEXT, color="negative", multi_line=True)
        return False
    except Exception as e:
        dialog_error(error=str(e), traceback=traceback.format_exc())
        return False
    added = paths[0].name if len(paths) == 1 else f"{len(paths)} files"
    ui.notify(f"{added} added to the queue")
    return True
