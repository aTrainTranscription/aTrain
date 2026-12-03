import os
import sys
from pathlib import Path, PureWindowsPath


def in_onedrive(path: Path) -> bool:
    """Whether `path` lies in a OneDrive folder (Windows only, #392). Ignores case, like Windows."""
    roots = map(os.environ.get, ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"))
    return sys.platform == "win32" and any(
        root and PureWindowsPath(path).is_relative_to(root) for root in roots
    )
