"""Processes the app starts must not outlive it when it is force-quit (#395).

Force Quit kills only the main process, so its NiceGUI pool worker and the progress
Manager have to notice on their own that their parent is gone.
"""

import os
import subprocess
import sys
import threading
import time

import psutil
import pytest
from aTrain_core.watchdog import start_parent_watchdog

APP = """
import multiprocessing, sys, time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

BUSY = Path(sys.argv[2])


def keep_busy(*args, **kwargs):
    BUSY.touch()
    time.sleep(120)


def busy_get_model():
    from aTrain_core import load_resources

    load_resources.load_model_config_file = keep_busy  # a long download
    load_resources.get_model("tiny")


def busy_transcribe():
    from aTrain_core import engine, transcribe
    from aTrain_core.settings import ComputeType, Device, Settings

    engine.backend_of = keep_busy  # a long transcription
    transcribe.transcribe(
        Settings(
            file=Path("audio.wav"), file_id="x", file_name="audio.wav", model="tiny",
            language="auto-detect", speaker_detection=False, speaker_count=None,
            device=Device.CPU, compute_type=ComputeType.INT8, timestamp="x",
            temperature=None,
        )
    )


if __name__ == "__main__":
    if sys.argv[1] == "manager":
        from aTrain_core.watchdog import watched_manager

        manager = watched_manager()
        BUSY.touch()
        print(manager._process.pid, flush=True)
    else:
        # Like run.cpu_bound: a spawned pool worker runs the job.
        pool = ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn"))
        pool.submit(globals()[sys.argv[1]])
        print(*pool._processes, flush=True)
    time.sleep(120)
"""


@pytest.mark.parametrize("job", ["busy_get_model", "busy_transcribe", "manager"])
def test_processes_of_the_app_exit_when_it_is_killed(job, tmp_path):
    script = tmp_path / "app.py"
    script.write_text(APP)
    busy = tmp_path / "busy"
    env = {**os.environ, "ATRAIN_USER_DIR": str(tmp_path / "user")}
    app = subprocess.Popen(
        [sys.executable, str(script), job, str(busy)], stdout=subprocess.PIPE, text=True, env=env
    )
    try:
        line = []
        reader = threading.Thread(target=lambda: line.append(app.stdout.readline()), daemon=True)
        reader.start()
        reader.join(60)
        assert line and line[0].strip(), "the app did not start its worker"
        child = psutil.Process(int(line[0]))
        deadline = time.monotonic() + 60
        while not busy.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        assert busy.exists()
    finally:
        app.kill()  # what Force Quit does: no chance to clean up
        app.wait(10)

    _, alive = psutil.wait_procs([child], timeout=10)
    for process in alive:
        process.kill()
    assert not alive


def test_watchdog_does_nothing_in_a_process_without_a_parent():
    # The CLI calls transcribe() and get_model() in its main process.
    from aTrain_core import watchdog

    before = threading.active_count()
    start_parent_watchdog()
    assert threading.active_count() == before
    assert not watchdog._started
