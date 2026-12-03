"""Start the real app queue with temporary data and publish a saved transcription."""

import asyncio

import aTrain_core.transcribe  # noqa: F401  pre-import so the splash import is instant
from aTrain.utils import queue_ui
from aTrain_core.globals import METADATA_FILENAME
from aTrain_core.jobs import FINAL_STATUSES, QUEUE_FILENAME, JobStatus
from aTrain_core.outputs import write_checkpoint
from aTrain_core.runner import RAW_CHECKPOINT
from nicegui.testing import User
from tests.unit.test_jobs import make_spec


async def test_startup_publishes_to_the_archive_and_keeps_the_queue_lock(
    user: User, tmp_path, monkeypatch
):
    await queue_ui.start_queue_service()
    service = await queue_ui.get_queue_service()
    try:
        assert service.store.root == tmp_path / "queue"
        assert service.store.transcript_root == tmp_path / "transcriptions"

        job_dir = service.store.job_dir("recording")
        source = job_dir / "input" / "recording.mp3"
        source.parent.mkdir(parents=True)
        source.write_bytes(b"audio")
        write_checkpoint(
            job_dir / RAW_CHECKPOINT,
            transcript={"segments": []},
            audio_duration=1,
            source=source,
        )
        spec = make_spec(id="recording", source=source, speaker_detection=False, export_dir=None)
        service.pause()
        service.enqueue([spec])

        # A second server has its own service, but must take the same OS lock.
        with monkeypatch.context() as second_server:
            second_server.setattr(queue_ui, "_service", None)
            await queue_ui.start_queue_service()
            assert queue_ui._service is None
            await user.open("/")
            await user.should_see(queue_ui.LOCKED_TEXT, retries=200)
            (add_button,) = user.find(marker="add_to_queue").elements
            assert not add_button.enabled

            service.resume()
            _, state = service.store.get(spec.id)
            async with asyncio.timeout(10):
                while state.status not in FINAL_STATUSES:
                    await asyncio.sleep(0.02)
            assert state.status == JobStatus.DONE, state.error
            assert (service.store.transcript_root / spec.id / METADATA_FILENAME).is_file()
            await user.should_see(queue_ui.LOCKED_TEXT)
    finally:
        await queue_ui._stop()


async def test_page_explains_when_startup_cannot_read_the_queue(user: User, tmp_path):
    manifest = tmp_path / "queue" / QUEUE_FILENAME
    jobs = manifest.parent / "jobs"
    upload = jobs / "recording" / "input" / "recording.mp3"
    upload.parent.mkdir(parents=True)
    upload.write_bytes(b"audio")
    manifest.write_text("invalid JSON", encoding="utf-8")

    await queue_ui.start_queue_service()
    assert queue_ui._service is None
    await user.open("/")
    await user.should_see("The queue could not start.", retries=200)
    await user.should_see("Could not read the queue manifest")
    await user.should_not_see(queue_ui.LOCKED_TEXT)
    await user.should_not_see(marker="queue_status")
    (add_button,) = user.find(marker="add_to_queue").elements
    assert not add_button.enabled
    assert manifest.read_text(encoding="utf-8") == "invalid JSON"
    assert upload.read_bytes() == b"audio"
