"""Hold the sleep lock only while a job runs (#394).

A lock for the whole life of the app kept laptops awake while aTrain sat idle.
"""

from collections.abc import Iterator
from contextlib import contextmanager

from aTrain_core.globals import FLATPAK
from wakepy import keep


@contextmanager
def keep_awake() -> Iterator[None]:
    # wakepy is disabled for Flatpak (commit 202f075).
    if FLATPAK:
        yield
        return
    with keep.running():
        yield
