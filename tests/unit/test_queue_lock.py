"""Unit tests for aTrain_core.jobs.QueueLock (one queue per machine)."""

import subprocess
import sys
import time

import pytest
from aTrain_core.jobs import QueueLock, QueueLockedError
from filelock import Timeout

HOLD_LOCK = """
import sys, time
from pathlib import Path
from aTrain_core.jobs import QueueLock
lock = QueueLock(Path(sys.argv[1]))  # keep a reference: a collected FileLock releases
lock.acquire()
print("locked", flush=True)
time.sleep(60)
"""


def reacquire_after_exit(root):
    lock = QueueLock(root)
    deadline = time.monotonic() + 2
    while True:
        try:
            lock.acquire()
        except QueueLockedError as error:
            # Windows may release byte-range locks shortly after the process has exited.
            if (
                sys.platform != "win32"
                or not isinstance(error.__cause__, Timeout)
                or time.monotonic() >= deadline
            ):
                raise
            time.sleep(0.05)
        else:
            lock.release()
            return


def test_lock_held_by_other_process_until_it_dies(tmp_path):
    holder = subprocess.Popen(
        [sys.executable, "-c", HOLD_LOCK, str(tmp_path)], stdout=subprocess.PIPE, text=True
    )
    try:
        assert holder.stdout.readline().strip() == "locked"
        with pytest.raises(QueueLockedError):
            QueueLock(tmp_path).acquire()
    finally:
        holder.kill()
        holder.wait(10)
    reacquire_after_exit(tmp_path)
