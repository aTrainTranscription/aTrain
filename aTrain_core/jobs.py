"""Transcription jobs: what to do (JobSpec), where a job is (JobState), and the queue file.

Imports only the standard library, filelock and aTrain_core, so the runner's child
processes and the CLI can use it without NiceGUI or torch.
"""

import json
import shutil
from collections.abc import Collection
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import datetime
from enum import StrEnum, auto
from pathlib import Path
from typing import Any

from filelock import FileLock, Timeout
from werkzeug.utils import secure_filename

from aTrain_core.globals import TIMESTAMP_FORMAT, claim_file_id, write_json_atomic
from aTrain_core.settings import ComputeType, Device, ModelKey, Settings

SCHEMA_VERSION = 1
QUEUE_FILENAME = "queue.json"
JOBS_DIRNAME = "jobs"
LOCK_FILENAME = ".lock"


@dataclass(frozen=True, slots=True)
class JobSpec:
    """What to do. Fixed once the job is created; all settings are captured when it is added."""

    id: str  # file id: names the job's folder in queue/jobs/ and later in transcriptions/
    source: Path  # absolute; browser uploads live in the job's input/ folder
    display_name: str  # original file name
    model: str
    language: str
    device: Device
    compute_type: ComputeType
    cpu_threads: int
    temperature: float | None
    initial_prompt: str | None
    speaker_detection: bool
    speaker_count: int | None
    export_dir: Path | None = None  # optional copy next to the source files

    @property
    def model_key(self) -> ModelKey:
        return ModelKey(self.model, self.device, self.compute_type, self.cpu_threads)

    def to_settings(self, *, timestamp: str, progress) -> Settings:
        return Settings(
            file=self.source,
            file_id=self.id,
            file_name=self.display_name,
            model=self.model,
            language=self.language,
            speaker_detection=self.speaker_detection,
            speaker_count=self.speaker_count,
            device=self.device,
            compute_type=self.compute_type,
            timestamp=timestamp,
            temperature=self.temperature,
            initial_prompt=self.initial_prompt,
            progress=progress,
            cpu_threads=self.cpu_threads,
        )

    def to_json(self) -> dict[str, Any]:
        data = {f.name: getattr(self, f.name) for f in fields(self)}
        data["source"] = str(self.source)
        data["export_dir"] = str(self.export_dir) if self.export_dir else None
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "JobSpec":
        return cls(  # unknown keys raise TypeError
            **{
                **data,
                "source": Path(data["source"]),
                "export_dir": Path(data["export_dir"]) if data.get("export_dir") else None,
                "device": Device(data["device"]),
                "compute_type": ComputeType(data["compute_type"]),
            }
        )


class JobStatus(StrEnum):
    QUEUED = auto()  # waiting; its checkpoints are reused when it runs
    RUNNING = auto()  # its transcription or speaker detection child is running
    DONE = auto()  # transcriptions/<id>/ complete
    FAILED = auto()
    CANCELLED = auto()


class Step(StrEnum):
    TRANSCRIPTION = auto()
    DIARIZATION = auto()
    OUTPUT = auto()


FINAL_STATUSES = {JobStatus.DONE, JobStatus.FAILED, JobStatus.CANCELLED}


@dataclass(slots=True)
class JobState:
    """Where the job is. Owned by the queue service."""

    status: JobStatus = JobStatus.QUEUED
    started_at: str | None = None  # metadata timestamp of the current run
    finished_at: str | None = None
    audio_duration: int | None = None
    failed_step: Step | None = None  # for display only
    error: str | None = None
    traceback: str | None = None
    warnings: list[str] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "JobState":
        failed_step = data.get("failed_step")
        return cls(  # unknown keys raise TypeError
            **{
                **data,
                "status": JobStatus(data["status"]),
                "failed_step": Step(failed_step) if failed_step else None,
            }
        )


class QueueRecoveryError(Exception):
    """The queue cannot be opened safely with the files on disk."""


class JobStore:
    """The queue on disk: one queue.json under `root`, rewritten atomically on every change.
    List order is queue order."""

    def __init__(self, root: Path, transcript_root: Path):
        self.root = root
        self.path = root / QUEUE_FILENAME
        self.jobs_root = root / JOBS_DIRNAME
        self.transcript_root = transcript_root
        self._loaded_jobs: list[tuple[JobSpec, JobState]] | None = None

    def reload(self) -> bool:
        """Read queue.json after taking the queue lock.

        Return whether a valid manifest exists, or raise QueueRecoveryError if it is unreadable.
        """
        jobs = self._load()
        self._loaded_jobs = jobs or []
        return jobs is not None

    @property
    def _jobs(self) -> list[tuple[JobSpec, JobState]]:
        if self._loaded_jobs is None:
            self._loaded_jobs = self._load() or []
        return self._loaded_jobs

    def new_job_id(self, display_name: str) -> str:
        """Claim a file id that is free in queue/jobs/ and transcriptions/ and create the
        job's folder. A folder without an entry in queue.json is a leftover."""
        now = datetime.now().strftime(TIMESTAMP_FORMAT)
        return claim_file_id(
            secure_filename(display_name), now, self.jobs_root, self.transcript_root
        )

    def job_dir(self, job_id: str) -> Path:
        """Everything of one job until it is done: input/ (browser uploads), checkpoints, log."""
        return self.jobs_root / job_id

    def add(self, specs: list[JobSpec]) -> None:
        known = {spec.id for spec, _ in self._jobs}
        for spec in specs:
            self._check_job_id(spec.id, known)
            known.add(spec.id)
        jobs = self._jobs + [(spec, JobState()) for spec in specs]
        self._save(jobs)
        self._loaded_jobs = jobs

    def get(self, job_id: str) -> tuple[JobSpec, JobState]:
        return self._jobs[self._index(job_id)]

    def jobs(self) -> list[tuple[JobSpec, JobState]]:
        return list(self._jobs)

    def update(self, job_id: str, **changes) -> JobState:
        """Change saved state fields."""
        index = self._index(job_id)
        spec, state = self._jobs[index]
        jobs = self._jobs.copy()
        jobs[index] = (spec, replace(state, **changes))
        self._save(jobs)
        # Keep existing readers' state references live, but only after the write succeeds.
        for name, value in changes.items():
            setattr(state, name, value)
        return state

    def move(self, job_id: str, delta: int) -> None:
        index = self._index(job_id)
        target = max(0, min(len(self._jobs) - 1, index + delta))
        jobs = self._jobs.copy()
        jobs.insert(target, jobs.pop(index))
        self._save(jobs)
        self._loaded_jobs = jobs

    def remove(self, *job_ids: str) -> None:
        """Remove the entries and delete their job folders. Source files outside the
        job folder and finished transcriptions are never touched."""
        removed = [self._jobs[self._index(job_id)] for job_id in job_ids]
        running = [spec.id for spec, state in removed if state.status == JobStatus.RUNNING]
        if running:
            raise ValueError(f"Cancel running jobs before removing them: {running}")
        jobs = [job for job in self._jobs if job[0].id not in job_ids]
        self._save(jobs)
        self._loaded_jobs = jobs
        for job_id in job_ids:
            shutil.rmtree(self.job_dir(job_id), ignore_errors=True)

    def clear_finished(self, job_ids: Collection[str]) -> None:
        """Remove the entries of `job_ids` that are still finished, with their job folders."""
        self.remove(
            *(
                spec.id
                for spec, state in self._jobs
                if spec.id in job_ids and state.status in FINAL_STATUSES
            )
        )

    def _index(self, job_id: str) -> int:
        for index, (spec, _) in enumerate(self._jobs):
            if spec.id == job_id:
                return index
        raise KeyError(job_id)

    def _load(self) -> list[tuple[JobSpec, JobState]] | None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("the manifest must be an object")
            version = data.get("schema_version")
            if type(version) is not int or version != SCHEMA_VERSION:
                raise ValueError(f"unsupported schema_version {version!r}")
            if not isinstance(data.get("jobs"), list):
                raise ValueError("the manifest must contain a list of jobs")
            jobs = [
                (JobSpec.from_json(job["spec"]), JobState.from_json(job["state"]))
                for job in data["jobs"]
            ]
            ids = set()
            for spec, _ in jobs:
                self._check_job_id(spec.id, ids)
                ids.add(spec.id)
            return jobs
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as e:
            raise QueueRecoveryError(
                f"Could not read the queue manifest at {self.path}: {e}"
            ) from e

    @staticmethod
    def _check_job_id(job_id: str, known: set[str]) -> None:
        if (
            not isinstance(job_id, str)
            or job_id in ("", ".", "..")
            or any(char in job_id for char in ("/", "\\", ":", "\0"))
        ):
            raise ValueError(f"Invalid job ID {job_id!r}")
        if job_id in known:
            raise ValueError(f"Job {job_id} is already in the queue")

    def _save(self, jobs: list[tuple[JobSpec, JobState]]) -> None:
        """Persist a proposed change before exposing it to readers or deleting files."""
        data = {
            "schema_version": SCHEMA_VERSION,
            "jobs": [{"spec": spec.to_json(), "state": state.to_json()} for spec, state in jobs],
        }
        write_json_atomic(self.path, data, indent=2)


class QueueLockedError(Exception):
    pass


class QueueLock:
    """OS-level lock on queue/.lock, held by the process that runs the queue.
    The OS releases it once that process and every child it forked have exited,
    so start the queue's child processes with `spawn`."""

    def __init__(self, root: Path):
        self.root = root
        self._lock = FileLock(root / LOCK_FILENAME)

    def acquire(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            self._lock.acquire(blocking=False)
        except Timeout as e:
            raise QueueLockedError("aTrain is already running in another window.") from e
        except OSError as e:  # e.g. a file system without locking: never run unlocked
            raise QueueLockedError(f"Could not lock the queue: {e}") from e

    def release(self) -> None:
        self._lock.release()
