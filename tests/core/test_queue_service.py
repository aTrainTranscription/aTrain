"""QueueService tests with a fake launcher: fake phase handles that answer like a child."""

import asyncio
from pathlib import Path

import pytest
from aTrain_core import outputs
from aTrain_core.jobs import JobStatus, JobStore, QueueLockedError, QueueRecoveryError, Step
from aTrain_core.queue_service import QueueService
from aTrain_core.runner import (
    RAW_CHECKPOINT,
    JobDone,
    JobFailed,
    JobProgress,
    PhaseDied,
    TranscriptionReady,
)
from aTrain_core.settings import ComputeType, Device
from tests.unit.test_jobs import make_spec


class FakeHandle:
    """Behaves like a phase child running one job. Per job id, `outcomes` says what
    happens. A job with a gate waits for it first."""

    def __init__(self, launcher, phase, job):
        self.launcher, self.phase, self.job = launcher, phase, job
        self.killed = asyncio.Event()
        self.reported = asyncio.Event()
        self.loop = asyncio.get_running_loop()

    async def events(self):
        launcher, job = self.launcher, self.job
        job_id = job.spec.id
        if job_id in launcher.gates:
            await launcher.gates[job_id].wait()
        outcome = launcher.outcomes.get(job_id, "done")
        yield JobProgress(job_id, "Transcribe", 1, 2)
        if outcome == "fail":
            yield JobFailed(job_id, Step.TRANSCRIPTION, "model error", "Traceback")
        elif outcome == "crash":
            yield PhaseDied(1)
            return
        elif outcome == "silent":
            return
        elif outcome == "hang":
            await self.killed.wait()
            yield PhaseDied(-9)
            return
        elif self.phase == 1 and job.spec.speaker_detection:
            path = job.work_dir / RAW_CHECKPOINT
            if outputs.read_checkpoint(path, job.spec.source) is None:
                outputs.write_checkpoint(
                    path, transcript={"segments": []}, audio_duration=5, source=job.spec.source
                )
            yield TranscriptionReady(job_id)
        else:
            job.output_dir.mkdir(parents=True, exist_ok=True)
            if outcome == "published":
                settings = job.spec.to_settings(timestamp=job.timestamp, progress={})
                outputs.create_metadata(settings, 5, job.output_dir)
                await self.killed.wait()
                yield PhaseDied(-9)
                return
            yield JobDone(job_id, 5, launcher.warnings.get(job_id, []))
        self.reported.set()
        if exit_gate := launcher.exit_gates.get((self.phase, job_id)):
            await exit_gate.wait()

    def kill(self):
        self.loop.call_soon_threadsafe(self.killed.set)


class FakeLauncher:
    def __init__(self):
        self.launches: list[tuple[int, object]] = []
        self.handles: list[FakeHandle] = []
        self.outcomes: dict[str, str] = {}
        self.gates: dict[str, asyncio.Event] = {}
        self.exit_gates: dict[tuple[int, str], asyncio.Event] = {}
        self.warnings: dict[str, list[str]] = {}
        self.launch_error_models: set[str] = set()

    def launch(self, phase):
        def launch(job):
            if phase == 1 and job.spec.model in self.launch_error_models:
                raise OSError("cannot start the process")
            self.launches.append((phase, job))
            handle = FakeHandle(self, phase, job)
            self.handles.append(handle)
            return handle

        return launch

    def dispatched(self) -> list[str]:
        return [handle.job.spec.id for handle in self.handles]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(outputs, "TRANSCRIPT_DIR", tmp_path / "transcriptions")
    launcher = FakeLauncher()
    store = JobStore(tmp_path / "queue", tmp_path / "transcriptions")
    service = QueueService(
        store, launch_phase1=launcher.launch(1), launch_phase2=launcher.launch(2)
    )
    return tmp_path, store, service, launcher


def spec(tmp_path, job_id, **overrides):
    source = tmp_path / f"{job_id}.mp3"
    source.write_bytes(b"audio " + job_id.encode())
    values = {
        "device": Device.CPU,
        "compute_type": ComputeType.INT8,
        "speaker_detection": False,
        "export_dir": None,
    }
    values.update(overrides)
    return make_spec(id=job_id, source=source, display_name=source.name, **values)


def status(store, job_id):
    return store.get(job_id)[1].status


async def until(condition, timeout=5.0):
    for _ in range(int(timeout / 0.01)):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition not reached")


async def settle(service):
    await until(
        lambda: all(
            state.status in {JobStatus.DONE, JobStatus.FAILED, JobStatus.CANCELLED}
            for _, state in service.jobs()
        )
    )


@pytest.fixture
async def started(env):
    _tmp_path, _store, service, _launcher = env
    await service.start()
    yield env
    await service.stop()


async def test_job_without_speaker_detection_is_done_in_phase_1(started):
    tmp_path, store, service, launcher = started
    staged = store.job_dir("a") / "input" / "a.mp3"
    staged.parent.mkdir(parents=True)
    staged.write_bytes(b"audio")
    launcher.warnings["a"] = ["Copy could not be completed"]
    job = spec(tmp_path, "a")
    service.enqueue([job.__class__.from_json({**job.to_json(), "source": str(staged)})])
    await settle(service)

    state = store.get("a")[1]
    assert state.status == JobStatus.DONE and (store.transcript_root / "a").is_dir()
    assert state.warnings == ["Copy could not be completed"]
    assert [phase for phase, _ in launcher.launches] == [1]
    assert not store.job_dir("a").exists()  # with the upload in it


async def test_speaker_detection_runs_right_after_the_transcription(started):
    tmp_path, store, service, launcher = started
    service.enqueue(
        [spec(tmp_path, "a", speaker_detection=True), spec(tmp_path, "b", speaker_detection=True)]
    )
    await settle(service)

    assert [phase for phase, _ in launcher.launches] == [1, 2, 1, 2]
    assert launcher.dispatched() == ["a", "a", "b", "b"]
    assert status(store, "a") == status(store, "b") == JobStatus.DONE


async def test_next_phase_and_next_job_wait_for_worker_exit(started):
    tmp_path, store, service, launcher = started
    phase1_exit = launcher.exit_gates[(1, "a")] = asyncio.Event()
    phase2_exit = launcher.exit_gates[(2, "a")] = asyncio.Event()
    service.enqueue([spec(tmp_path, "a", speaker_detection=True), spec(tmp_path, "b")])

    try:
        await until(lambda: launcher.handles and launcher.handles[0].reported.is_set())
        assert launcher.dispatched() == ["a"]
        assert status(store, "a") == JobStatus.RUNNING
        phase1_exit.set()
        await until(lambda: len(launcher.handles) == 2 and launcher.handles[1].reported.is_set())
        assert launcher.dispatched() == ["a", "a"]
        phase2_exit.set()
        await settle(service)
        assert launcher.dispatched() == ["a", "a", "b"]
    finally:
        phase1_exit.set()
        phase2_exit.set()


async def test_jobs_run_in_queue_order(started):
    tmp_path, _store, service, launcher = started
    service.pause()
    service.enqueue([spec(tmp_path, "a"), spec(tmp_path, "b", model="small"), spec(tmp_path, "c")])
    service.resume()
    await settle(service)

    assert launcher.dispatched() == ["a", "b", "c"]
    assert [job.spec.model for _, job in launcher.launches] == [
        "large-v3-turbo",
        "small",
        "large-v3-turbo",
    ]


async def test_cancelled_job_is_never_started(started):
    tmp_path, store, service, launcher = started
    launcher.gates["a"] = asyncio.Event()
    service.enqueue([spec(tmp_path, "a"), spec(tmp_path, "b"), spec(tmp_path, "c")])
    await until(lambda: launcher.dispatched() == ["a"])

    await service.cancel(["b"])
    service.move("c", -1)
    launcher.gates["a"].set()
    await settle(service)

    assert launcher.dispatched() == ["a", "c"]
    assert status(store, "b") == JobStatus.CANCELLED


def ids(service):
    return [spec.id for spec, _ in service.jobs()]


def test_move_swaps_queued_neighbours_only(env):
    tmp_path, store, service, _launcher = env
    store.add([spec(tmp_path, job_id) for job_id in "abcde"])
    store.update("a", status=JobStatus.RUNNING)  # running
    store.update("c", status=JobStatus.CANCELLED)

    service.move("d", -1)  # over the cancelled job to b, not below the running job
    assert ids(service) == ["a", "d", "b", "c", "e"]
    service.move("d", -1)  # first queued
    service.move("a", 1)  # not queued
    service.move("c", -1)  # not queued
    service.move("e", 1)  # last queued
    assert ids(service) == ["a", "d", "b", "c", "e"]
    service.move("d", 1)
    assert ids(service) == ["a", "b", "d", "c", "e"]
    service.move("d", 1)  # over the cancelled job to e
    assert ids(service) == ["a", "b", "c", "e", "d"]


async def test_cancel_the_running_job(started):
    tmp_path, store, service, launcher = started
    launcher.outcomes["a"] = "hang"
    service.enqueue([spec(tmp_path, "a"), spec(tmp_path, "b")])
    await until(lambda: status(store, "a") == JobStatus.RUNNING)

    await service.cancel(["a"])
    await settle(service)

    assert status(store, "a") == JobStatus.CANCELLED and not service.cancelling
    assert status(store, "b") == JobStatus.DONE
    assert len(launcher.launches) == 2  # b ran in a new child


async def test_cancel_after_publication_before_outcome_keeps_completed_job(started):
    tmp_path, store, service, launcher = started
    launcher.outcomes["a"] = "published"
    service.enqueue([spec(tmp_path, "a", export_dir=tmp_path / "export"), spec(tmp_path, "b")])
    archived = store.transcript_root / "a"
    await until(lambda: (archived / outputs.METADATA_FILENAME).is_file())
    assert status(store, "a") == JobStatus.RUNNING

    await service.cancel(["a"])
    await settle(service)

    state = store.get("a")[1]
    assert state.status == JobStatus.DONE and state.audio_duration == 5
    assert state.warnings and "export warnings" in state.warnings[0]
    assert archived.is_dir() and launcher.handles[0].killed.is_set()
    assert status(store, "b") == JobStatus.DONE


async def test_clear_stops_running_job_before_removing_all_queue_files(started):
    tmp_path, store, service, launcher = started
    launcher.outcomes["a"] = "hang"
    service.enqueue([spec(tmp_path, "a", speaker_detection=True), spec(tmp_path, "b")])
    await until(lambda: status(store, "a") == JobStatus.RUNNING)
    folders = [store.job_dir(job_id) for job_id in "ab"]
    for directory in folders:
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "raw_transcript.json").write_text("checkpoint")

    await service.clear()

    assert launcher.handles[0].killed.is_set()
    assert launcher.dispatched() == ["a"]  # no diarization or next job after the cancel
    assert service._handle is None and service._in_flight is None
    assert service.jobs() == JobStore(store.root, store.transcript_root).jobs() == []
    assert all(not directory.exists() for directory in folders)
    assert all((tmp_path / f"{job_id}.mp3").exists() for job_id in "ab")
    service.enqueue([spec(tmp_path, "c")])
    await settle(service)
    assert status(store, "c") == JobStatus.DONE


async def test_clear_waits_for_final_child_events_and_blocks_new_jobs(started):
    tmp_path, store, service, launcher = started
    launcher.gates["a"] = asyncio.Event()
    service.enqueue([spec(tmp_path, "a", speaker_detection=True)])
    await until(lambda: launcher.dispatched() == ["a"])
    store.job_dir("a").mkdir(parents=True)
    clearing = asyncio.create_task(service.clear())
    await until(lambda: launcher.handles[0].killed.is_set())

    assert not clearing.done()
    assert store.job_dir("a").exists()
    with pytest.raises(ValueError, match="being cleared"):
        service.enqueue([spec(tmp_path, "b")])
    service.resume()  # another page must not start the second phase during deletion
    launcher.gates["a"].set()
    await clearing

    assert service.jobs() == []
    assert [phase for phase, _ in launcher.launches] == [1]
    assert not store.transcript_root.exists() and not store.job_dir("a").exists()


async def test_cancel_while_the_transcription_ends(started):
    tmp_path, store, service, launcher = started
    launcher.gates["a"] = asyncio.Event()
    service.enqueue([spec(tmp_path, "a", speaker_detection=True)])
    await until(lambda: launcher.dispatched() == ["a"])

    await service.cancel(["a"])  # the kill is requested while the job is in flight...
    launcher.gates["a"].set()  # ...but the transcription was already done
    await settle(service)

    assert status(store, "a") == JobStatus.CANCELLED and not service.cancelling
    assert [phase for phase, _ in launcher.launches] == [1]
    assert (store.job_dir("a") / RAW_CHECKPOINT).is_file()
    service.retry("a")  # phase 1 reuses the transcription
    await settle(service)
    assert status(store, "a") == JobStatus.DONE
    assert [phase for phase, _ in launcher.launches] == [1, 1, 2]


async def test_pause_during_transcription_does_not_start_phase_2(started):
    tmp_path, store, service, launcher = started
    launcher.gates["a"] = asyncio.Event()
    service.enqueue([spec(tmp_path, "a", speaker_detection=True)])
    await until(lambda: launcher.dispatched() == ["a"])

    service.pause()
    launcher.gates["a"].set()
    await until(lambda: status(store, "a") == JobStatus.QUEUED)  # back, with its transcription
    await asyncio.sleep(0.1)
    assert [phase for phase, _ in launcher.launches] == [1]
    assert (store.job_dir("a") / RAW_CHECKPOINT).is_file()

    service.resume()
    await settle(service)
    assert status(store, "a") == JobStatus.DONE
    assert [phase for phase, _ in launcher.launches] == [1, 1, 2]


async def test_pause_and_resume(started):
    tmp_path, store, service, launcher = started
    service.pause()
    service.enqueue([spec(tmp_path, "a")])
    await asyncio.sleep(0.1)
    assert launcher.launches == []
    service.resume()
    await settle(service)
    assert status(store, "a") == JobStatus.DONE


async def test_missing_source_fails_and_the_next_job_runs(started):
    tmp_path, store, service, _launcher = started
    service.pause()
    service.enqueue([spec(tmp_path, "a"), spec(tmp_path, "b")])
    (tmp_path / "a.mp3").unlink()
    service.resume()
    await settle(service)

    assert store.get("a")[1].error == "Source file not found"
    assert status(store, "b") == JobStatus.DONE


async def test_failed_job_does_not_stop_the_queue(started):
    tmp_path, store, service, launcher = started
    launcher.outcomes["a"] = "fail"
    service.enqueue([spec(tmp_path, "a"), spec(tmp_path, "b")])
    await settle(service)

    state = store.get("a")[1]
    assert (state.status, state.failed_step, state.error) == (
        JobStatus.FAILED,
        Step.TRANSCRIPTION,
        "model error",
    )
    assert status(store, "b") == JobStatus.DONE


@pytest.mark.parametrize("outcome", ["crash", "silent"])
async def test_exit_without_outcome_fails_only_that_job(started, outcome):
    tmp_path, store, service, launcher = started
    launcher.outcomes["a"] = outcome
    service.enqueue([spec(tmp_path, "a", speaker_detection=True), spec(tmp_path, "b")])
    await until(lambda: status(store, "b") == JobStatus.DONE)

    assert status(store, "a") == JobStatus.FAILED
    assert "stopped unexpectedly" in store.get("a")[1].error
    assert launcher.dispatched() == ["a", "b"]


async def test_retry_runs_the_job_again_at_the_end(started):
    tmp_path, store, service, launcher = started
    launcher.outcomes["a"] = "fail"
    service.enqueue([spec(tmp_path, "a"), spec(tmp_path, "b")])
    await settle(service)
    launcher.outcomes["a"] = "done"

    service.retry("a")
    assert ids(service) == ["b", "a"]
    await settle(service)

    state = store.get("a")[1]
    assert state.status == JobStatus.DONE and state.error is None


async def test_launch_error_fails_only_that_job(started):
    tmp_path, store, service, launcher = started
    launcher.launch_error_models.add("large-v3-turbo")
    service.pause()
    service.enqueue([spec(tmp_path, "a"), spec(tmp_path, "b", model="small")])
    service.resume()
    await settle(service)

    assert "cannot start the process" in store.get("a")[1].error
    assert status(store, "b") == JobStatus.DONE


async def test_recovery_after_a_restart(env):
    tmp_path, store, service, _launcher = env
    store.add(
        [
            spec(tmp_path, "a"),
            spec(tmp_path, "b", speaker_detection=True),
            spec(tmp_path, "c", speaker_detection=True),
            spec(tmp_path, "done"),
        ]
    )
    for job_id in "abc":
        store.update(job_id, status=JobStatus.RUNNING)
    store.update("done", status=JobStatus.DONE)
    b_spec = store.get("b")[0]
    outputs.write_checkpoint(
        store.job_dir("b") / RAW_CHECKPOINT,
        transcript={"segments": []},
        audio_duration=5,
        source=b_spec.source,
    )
    store.job_dir("a").mkdir(parents=True)
    store.job_dir("done").mkdir(parents=True)  # the app ended before deleting it
    abandoned = store.job_dir("abandoned")  # e.g. a page closed before adding its files
    abandoned.mkdir(parents=True)
    service.pause()

    await service.start()
    try:
        assert [status(store, job_id) for job_id in "abc"] == [JobStatus.QUEUED] * 3
        assert (store.job_dir("b") / RAW_CHECKPOINT).is_file()  # phase 1 reuses it
        assert store.job_dir("a").exists()
        assert not abandoned.exists() and not store.job_dir("done").exists()
    finally:
        await service.stop()


@pytest.mark.parametrize(
    "damaged_manifest",
    [b"{not json", b'{"schema_version": 2, "jobs": []}', None],
    ids=["malformed", "unsupported", "missing"],
)
async def test_recovery_preserves_upload_and_checkpoint(env, damaged_manifest):
    _, store, service, launcher = env
    upload = store.job_dir("a") / "input" / "recording.mp3"
    upload.parent.mkdir(parents=True)
    upload.write_bytes(b"staged upload")
    store.add([make_spec(id="a", source=upload)])
    store.update("a", status=JobStatus.RUNNING)
    checkpoint = store.job_dir("a") / RAW_CHECKPOINT
    outputs.write_checkpoint(
        checkpoint, transcript={"segments": []}, audio_duration=5, source=upload
    )
    saved_manifest, saved_checkpoint = store.path.read_bytes(), checkpoint.read_bytes()
    if damaged_manifest is None:
        store.path.unlink()
    else:
        store.path.write_bytes(damaged_manifest)

    try:
        with pytest.raises(QueueRecoveryError, match="queue manifest"):
            await service.start()
        assert launcher.dispatched() == []
        assert upload.read_bytes() == b"staged upload"
        assert checkpoint.read_bytes() == saved_checkpoint
        if damaged_manifest is None:
            assert not store.path.exists()
        else:
            assert store.path.read_bytes() == damaged_manifest
        assert list(store.root.glob("queue.json*")) == (
            [] if damaged_manifest is None else [store.path]
        )

        store.path.write_bytes(saved_manifest)
        recovered_store = JobStore(store.root, store.transcript_root)
        recovered = QueueService(
            recovered_store, launch_phase1=launcher.launch(1), launch_phase2=launcher.launch(2)
        )
        launcher.gates["a"] = asyncio.Event()
        await recovered.start()
        try:
            await until(lambda: launcher.dispatched() == ["a"])
            assert launcher.handles[0].job.spec.source == upload
            assert checkpoint.read_bytes() == saved_checkpoint
            launcher.gates["a"].set()
            await settle(recovered)
            assert status(recovered_store, "a") == JobStatus.DONE
        finally:
            launcher.gates["a"].set()
            await recovered.stop()
    finally:
        await service.stop()


async def test_fresh_queue_records_an_empty_manifest_before_staging(env):
    _, store, service, launcher = env
    assert not store.root.exists()
    await service.start()
    try:
        upload = store.job_dir(store.new_job_id("unsubmitted.mp3")) / "input" / "unsubmitted.mp3"
        upload.parent.mkdir()
        upload.write_bytes(b"audio")
    finally:
        await service.stop()

    next_store = JobStore(store.root, store.transcript_root)
    assert next_store.reload() is True
    next_service = QueueService(next_store, launch_phase1=launcher.launch(1))
    await next_service.start()
    try:
        assert not upload.exists()
        assert next_service.jobs() == []
        assert launcher.dispatched() == []
    finally:
        await next_service.stop()


async def test_locked_queue_start_does_not_read_manifest_or_clean_folders(started, monkeypatch):
    tmp_path, store, service, launcher = started
    service.pause()
    service.enqueue([spec(tmp_path, "a")])
    upload = store.job_dir("unsubmitted") / "input" / "upload.mp3"
    upload.parent.mkdir(parents=True)
    upload.write_bytes(b"staged upload")
    manifest = store.path.read_bytes()
    read_text = Path.read_text

    def read_only_when_locked(path, *args, **kwargs):
        if path == store.path:
            pytest.fail("another service read the manifest before acquiring the lock")
        return read_text(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_text", read_only_when_locked)
        other = QueueService(JobStore(store.root, store.transcript_root))
        with pytest.raises(QueueLockedError, match="already running"):
            await other.start()

    assert store.path.read_bytes() == manifest
    assert upload.read_bytes() == b"staged upload"
    service.resume()
    await settle(service)
    assert launcher.dispatched() == ["a"]
    assert status(store, "a") == JobStatus.DONE


async def test_stop_puts_the_running_job_back(env):
    tmp_path, store, service, launcher = env
    launcher.outcomes["a"] = "hang"
    await service.start()
    service.enqueue([spec(tmp_path, "a")])
    await until(lambda: status(store, "a") == JobStatus.RUNNING)

    await service.stop()

    assert status(store, "a") == JobStatus.QUEUED
    second = QueueService(store)
    second._lock.acquire()  # the lock was released
    second._lock.release()
