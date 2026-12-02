"""Own module without heavy imports: the manager process in transcribe.py imports it too."""

import multiprocessing
import os
import threading


def start_parent_watchdog() -> None:
    """Exit this child process when its parent is gone, even if the parent was killed."""

    def watch() -> None:
        multiprocessing.parent_process().join()
        os._exit(1)

    threading.Thread(target=watch, daemon=True).start()
