"""Find an installed program. The current folder is never searched: it can be an untrusted project."""

import os
import sys
from pathlib import Path


def find(name: str) -> str | None:
    endings = (".exe", ".cmd") if sys.platform == "win32" else ("",)
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        folder = folder.strip('"')
        if not os.path.isabs(folder):
            continue
        for ending in endings:
            path = Path(folder) / (name + ending)
            if path.is_file() and os.access(path, os.X_OK):
                return str(path)
    return None
