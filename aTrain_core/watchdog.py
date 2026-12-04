"""Own module without heavy imports: every watched manager process imports it."""

import multiprocessing
import os
import threading
from multiprocessing.managers import SyncManager

_started = False


def start_parent_watchdog() -> None:
    """Exit this child process when its parent is gone, even if the parent was killed.

    Safe to call more than once: a process that runs many jobs, such as a worker of
    the NiceGUI process pool, starts a single watchdog. Does nothing in a process
    that has no multiprocessing parent, e.g. the CLI."""
    global _started
    parent = multiprocessing.parent_process()
    if parent is None or _started:
        return
    _started = True

    def watch() -> None:
        parent.join()
        os._exit(1)

    threading.Thread(target=watch, daemon=True).start()


def watched_manager(ctx=None) -> SyncManager:
    """A started multiprocessing Manager whose server process exits with its parent."""
    manager = SyncManager(ctx=ctx)
    manager.start(start_parent_watchdog)  # Manager() takes no initializer
    return manager
