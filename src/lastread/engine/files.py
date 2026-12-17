"""How a file that is kept is replaced: whole or not at all."""

from __future__ import annotations

import contextlib
import os
import tempfile


def replace(path: str, data: str | bytes) -> None:
    """data as the file at path, readable by its owner only. Who reads it
    meanwhile sees the old one, never half, and so it stays when this fails
    (OSError). Each call has a temporary file of its own beside it, hidden and
    ending in .tmp, so that two at once do not write through each other."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", prefix=f".{os.path.basename(path)}.", suffix=".tmp")  # made 0600
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data.encode() if isinstance(data, str) else data)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
