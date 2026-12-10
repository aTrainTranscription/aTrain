import ntpath
import os
import sys
from pathlib import Path, PureWindowsPath


def in_onedrive(path: Path) -> bool:
    """Whether `path` lies in a OneDrive folder (Windows only, #392). Ignores case, like Windows."""
    if sys.platform != "win32":
        return False
    full = PureWindowsPath(ntpath.abspath(path))  # resolves "..", so it cannot hide or fake a match
    roots = map(os.environ.get, ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"))
    return any(root and full.is_relative_to(ntpath.abspath(root)) for root in roots)
