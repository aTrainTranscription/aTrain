"""Unit tests for aTrain_core.jobs.JobStore (queue.json persistence)."""

import json
from pathlib import Path

import pytest
from aTrain_core import jobs
from aTrain_core.jobs import JobStatus, JobStore
from tests.unit.test_jobs import make_spec


def ids(store: JobStore) -> list[str]:
    return [spec.id for spec, _ in store.jobs()]


def test_add_and_reload(tmp_path):
    store = JobStore(tmp_path, tmp_path / "transcriptions")
    store.add([make_spec(id="a"), make_spec(id="b", speaker_detection=False)])
    store.update("a", status=JobStatus.RUNNING, started_at="2026-09-30 14-06-40")

    reloaded = JobStore(tmp_path, tmp_path / "transcriptions")
    assert ids(reloaded) == ["a", "b"]
    assert reloaded.get("a") == store.get("a")
    assert not (tmp_path / "queue.json.tmp").exists()


def test_new_job_id_creates_the_job_folder(tmp_path):
    store = JobStore(tmp_path / "queue", tmp_path / "transcriptions")
    first, second = store.new_job_id("interview.mp3"), store.new_job_id("interview.mp3")
    assert first != second
    assert store.job_dir(first).is_dir() and store.job_dir(second).is_dir()
    assert store.job_dir(first).parent == tmp_path / "queue" / "jobs"
    store.add([make_spec(id=job_id) for job_id in (first, second)])
    assert ids(JobStore(store.root, store.transcript_root)) == [first, second]


def test_removing_a_finished_job_keeps_its_transcription(tmp_path):
    store = JobStore(tmp_path / "queue", tmp_path / "transcriptions")
    job_id = store.new_job_id("interview.mp3")
    store.add([make_spec(id=job_id)])
    output = store.transcript_root / job_id / "transcription.txt"
    output.parent.mkdir(parents=True)
    output.write_text("Finished transcript")
    store.update(job_id, status=JobStatus.DONE)

    store.remove(job_id)

    assert not store.job_dir(job_id).exists()
    assert output.read_text() == "Finished transcript"


def test_running_jobs_are_not_removed(tmp_path):
    store = JobStore(tmp_path / "queue", tmp_path / "transcriptions")
    job_id = store.new_job_id("interview.mp3")
    store.add([make_spec(id=job_id)])
    store.update(job_id, status=JobStatus.RUNNING)

    with pytest.raises(ValueError, match="Cancel running jobs"):
        store.remove(job_id)

    assert ids(store) == [job_id] and store.job_dir(job_id).is_dir()


def test_move(tmp_path):
    store = JobStore(tmp_path, tmp_path / "transcriptions")
    store.add([make_spec(id=job_id) for job_id in "abc"])
    store.move("c", -1)
    assert ids(store) == ["a", "c", "b"]
    store.move("a", -1)  # already first
    store.move("a", 5)  # clamped to the end
    assert ids(JobStore(tmp_path, tmp_path / "transcriptions")) == ["c", "b", "a"]


def test_reload_distinguishes_missing_manifest_from_valid_empty_queue(tmp_path):
    root = tmp_path / "queue"
    store = JobStore(root, tmp_path / "transcriptions")
    assert store.reload() is False
    assert store.jobs() == []
    assert not root.exists()

    root.mkdir()
    store.path.write_text('{"schema_version": 1, "jobs": []}', encoding="utf-8")
    assert store.reload() is True
    assert store.jobs() == []


@pytest.mark.parametrize(
    "manifest",
    [
        "{not json",
        '{"schema_version": 2, "jobs": []}',
        '{"schema_version": true, "jobs": []}',
        '{"schema_version": 1, "jobs": {}}',
    ],
)
def test_unreadable_queue_is_preserved(tmp_path, manifest):
    path = tmp_path / "queue.json"
    path.write_text(manifest, encoding="utf-8")
    store = JobStore(tmp_path, tmp_path / "transcriptions")
    assert path.read_text(encoding="utf-8") == manifest
    with pytest.raises(jobs.QueueRecoveryError, match="Could not read the queue manifest"):
        store.reload()
    assert path.read_text(encoding="utf-8") == manifest
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("bad_id", ["", "..", "nested/folder", "nested\\folder", "C:drive"])
def test_invalid_job_ids_cannot_be_added(tmp_path, bad_id):
    store = JobStore(tmp_path, tmp_path / "transcriptions")
    store.add([make_spec(id="a")])
    saved = store.path.read_bytes()

    with pytest.raises(ValueError, match="Invalid job ID"):
        store.add([make_spec(id=bad_id)])

    assert store.path.read_bytes() == saved
    assert ids(store) == ["a"]


@pytest.mark.parametrize("bad_id", [42, "../abandoned", "a"])
def test_invalid_or_duplicate_manifest_ids_require_recovery(tmp_path, bad_id):
    store = JobStore(tmp_path, tmp_path / "transcriptions")
    store.add([make_spec(id="a"), make_spec(id="b")])
    manifest = json.loads(store.path.read_bytes())
    manifest["jobs"][1]["spec"]["id"] = bad_id
    saved = json.dumps(manifest)
    store.path.write_text(saved, encoding="utf-8")

    with pytest.raises(jobs.QueueRecoveryError, match="Could not read the queue manifest"):
        store.reload()

    assert store.path.read_text(encoding="utf-8") == saved
    assert ids(store) == ["a", "b"]


def test_construction_defers_reads_and_reports_read_errors(tmp_path, monkeypatch):
    store = JobStore(tmp_path, tmp_path / "transcriptions")
    store.add([make_spec(id="a")])
    saved = store.path.read_bytes()

    def denied(*args, **kwargs):
        raise PermissionError("antivirus")

    monkeypatch.setattr(Path, "read_text", denied)
    reloaded = JobStore(tmp_path, tmp_path / "transcriptions")
    with pytest.raises(jobs.QueueRecoveryError, match="antivirus"):
        reloaded.reload()

    assert store.path.read_bytes() == saved
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith("queue.json")] == ["queue.json"]


def test_remove_deletes_the_job_folder_only(tmp_path):
    outside = tmp_path / "Interviews" / "interview.mp3"
    outside.parent.mkdir()
    outside.write_text("audio")
    store = JobStore(tmp_path / "queue", tmp_path / "transcriptions")
    uploaded, local = store.new_job_id("upload.mp3"), store.new_job_id("interview.mp3")
    staged = store.job_dir(uploaded) / "input" / "upload.mp3"
    staged.parent.mkdir()
    staged.write_text("audio")
    store.add([make_spec(id=uploaded, source=staged), make_spec(id=local, source=outside)])

    store.remove(uploaded, local)

    assert store.jobs() == []
    assert list(store.jobs_root.iterdir()) == []
    assert outside.exists()


def test_clear_finished_removes_only_the_given_jobs_that_are_still_finished(tmp_path):
    store = JobStore(tmp_path, tmp_path / "transcriptions")
    store.add([make_spec(id=job_id, speaker_detection=False) for job_id in "abcde"])
    for job_id in "abce":
        store.update(job_id, status=JobStatus.RUNNING)
    store.update("a", status=JobStatus.DONE)
    store.update("b", status=JobStatus.FAILED)
    store.update("e", status=JobStatus.FAILED)  # finished after the list was shown

    store.clear_finished(["a", "b", "c", "d", "gone"])  # c is running again, d queued

    assert ids(store) == ["c", "d", "e"]


@pytest.mark.parametrize("operation", ["update", "remove"])
def test_failed_save_preserves_memory_disk_and_files(tmp_path, monkeypatch, operation):
    store = JobStore(tmp_path / "queue", tmp_path / "transcriptions")
    store.add([make_spec(id="a"), make_spec(id="b")])
    store.update("a", status=JobStatus.CANCELLED)
    upload = store.job_dir("a") / "input" / "audio.mp3"
    upload.parent.mkdir(parents=True)
    upload.write_bytes(b"audio")
    checkpoint = store.job_dir("a") / "checkpoint.json"
    checkpoint.write_text("checkpoint")
    state = store.get("a")[1]
    before = [(spec.to_json(), state.to_json()) for spec, state in store.jobs()]
    saved = store.path.read_bytes()

    def disk_full(*args):
        raise OSError("disk full")

    monkeypatch.setattr("os.replace", disk_full)
    actions = {
        "update": lambda: store.update("a", status=JobStatus.QUEUED, error="changed"),
        "remove": lambda: store.remove("a"),
    }
    with pytest.raises(OSError, match="disk full"):
        actions[operation]()

    assert [(spec.to_json(), state.to_json()) for spec, state in store.jobs()] == before
    assert store.get("a")[1] is state
    assert store.path.read_bytes() == saved
    assert upload.read_bytes() == b"audio"
    assert checkpoint.read_text() == "checkpoint"
