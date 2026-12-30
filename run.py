"""Start file for agents. Use `python -I /path/to/run.py ...` from any folder.

`-I` stops Python from loading files out of the current folder, which can be an untrusted project.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from safereach.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
