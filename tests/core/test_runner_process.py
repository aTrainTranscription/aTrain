"""Runner tests with real spawned children and fake models (tests/fakes/runner.py)."""

import asyncio
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import psutil
import pytest
from aTrain_core import runner
from aTrain_core.globals import TIMESTAMP_FORMAT
from aTrain_core.jobs import Step
from tests.unit.test_jobs import make_spec

FIXTURE = Path(__file__).parent.parent / "fixtures" / "sample_short.mp3"
FACTORY = "tests.fakes.runner:load_transcriber"
REPO_ROOT = Path(__file__).parent.parent.parent


@pytest.fixture
def jobs(tmp_path, monkeypatch):
    """Two jobs on copies of the fixture; children write into an archive under tmp_path."""
    monkeypatch.setenv("ATRAIN_USER_DIR", str(tmp_path / "atrain"))
    monkeypatch.delenv("FAKE_RUNNER", raising=False)
    timestamp = datetime.now().strftime(TIMESTAMP_FORMAT)
    result = []
    for job_id in ("job1", "job2"):
        source = tmp_path / f"{job_id}.mp3"
        shutil.copy(FIXTURE, source)
        spec = make_spec(
            id=job_id,
            source=source,
            display_name=source.name,
            speaker_detection=False,
            export_dir=None,
        )
        result.append(
            runner.PhaseJob(
                spec,
                timestamp,
                tmp_path / "atrain" / "queue" / "jobs" / job_id,
                tmp_path / "atrain" / "transcriptions" / job_id,
            )
        )
    return result


def fake(monkeypatch, **config):
    monkeypatch.setenv("FAKE_RUNNER", json.dumps(config))


async def drive(handle: runner.PhaseHandle, on_event=None) -> list:
    """Return all events of the child."""
    events = []
    async for event in handle.events():
        events.append(event)
        if on_event:
            on_event(event)
    return events


def kinds(events) -> list[str]:
    return [type(e).__name__ for e in events if not isinstance(e, runner.JobProgress)]


def test_events_arrive_in_order(jobs):
    events = asyncio.run(drive(runner.launch_phase1(jobs[0], FACTORY)))

    assert kinds(events) == ["JobDone"]
    assert isinstance(events[0], runner.JobProgress)
    assert isinstance(events[-1], runner.JobDone) and events[-1].job_id == "job1"


def test_speaker_detection_job_reports_ready_after_transcription(jobs):
    job = replace(jobs[0], spec=replace(jobs[0].spec, speaker_detection=True))
    events = asyncio.run(drive(runner.launch_phase1(job, FACTORY)))

    assert kinds(events) == ["TranscriptionReady"]
    assert events[-1] == runner.TranscriptionReady("job1")
    assert (job.work_dir / runner.RAW_CHECKPOINT).is_file()
    assert not job.output_dir.exists()


def test_factory_error_is_a_job_failure(jobs):
    events = asyncio.run(drive(runner.launch_phase1(jobs[0], "tests.fakes.runner:missing")))

    assert kinds(events) == ["JobFailed"]
    assert events[-1].job_id == "job1"
    assert events[-1].step == Step.TRANSCRIPTION
    assert "missing" in events[-1].error


def test_crash_during_job_gives_phase_died(jobs, monkeypatch):
    fake(monkeypatch, crash_on_job=1)
    events = asyncio.run(drive(runner.launch_phase1(jobs[0], FACTORY)))

    assert kinds(events) == ["PhaseDied"]
    assert events[-1].exitcode == 1


def test_kill_during_a_slow_job(jobs, monkeypatch):
    fake(monkeypatch, sleep=60)
    handle = runner.launch_phase1(jobs[0], FACTORY)

    def kill_when_transcribing(event):
        if isinstance(event, runner.JobProgress):
            handle.kill()

    started = time.monotonic()
    events = asyncio.run(drive(handle, kill_when_transcribing))

    assert time.monotonic() - started < 30
    assert not handle.process.is_alive()
    assert isinstance(events[-1], runner.PhaseDied)


@pytest.mark.skipif(sys.platform == "win32", reason="SIGINT via os.kill is POSIX")
def test_child_ignores_sigint_of_the_terminal(jobs, monkeypatch):
    fake(monkeypatch, sleep=1)
    handle = runner.launch_phase1(jobs[0], FACTORY)

    def interrupt_when_transcribing(event):
        if isinstance(event, runner.JobProgress) and event.current == 0:  # the job has started
            os.kill(handle.process.pid, signal.SIGINT)

    events = asyncio.run(drive(handle, interrupt_when_transcribing))

    assert kinds(events) == ["JobDone"]


HELPER = """
import sys, time
from pathlib import Path
from aTrain_core import runner
from tests.unit.test_jobs import make_spec

source, work_dir = Path(sys.argv[2]), Path(sys.argv[3])
spec = make_spec(id="slow", source=source, display_name=source.name, speaker_detection=False)
job = runner.PhaseJob(spec, "2026-09-30 14-05-12", work_dir, work_dir.parent / "out")
handle = runner.launch_phase1(job, sys.argv[1])
while not isinstance(handle.conn.recv(), runner.JobProgress):
    pass
print(handle.process.pid, flush=True)  # the child is now busy with a 60 s job
time.sleep(60)
"""


def test_watchdog_ends_busy_child_when_parent_dies(jobs, monkeypatch):
    fake(monkeypatch, sleep=60)
    job = jobs[0]
    helper = subprocess.Popen(
        [sys.executable, "-c", HELPER, FACTORY, str(job.spec.source), str(job.work_dir)],
        cwd=REPO_ROOT,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        child = psutil.Process(int(helper.stdout.readline()))
    finally:
        helper.kill()
        helper.wait(10)

    # The child doesn't read the pipe while it works; only its watchdog can end it.
    try:
        child.wait(timeout=10)
    except psutil.TimeoutExpired:
        child.kill()
        raise
