"""Write the files `sop` keeps between runs, whole or not at all."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path


def write_private_json(path: Path, payload: object, *, sort_keys: bool = False) -> None:
    """Replace `path` with `payload` as JSON, readable only by its owner.

    The JSON goes to a temporary file beside `path`, which replaces it only
    once it is on disk, so a power cut or a full disk leaves the old file
    whole. The temporary file is created with mode 0600 and keeps it.
    """

    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            # Short and fixed: the file's own name may already be as long as
            # the system allows.
            prefix=".sop-",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary_name = temporary.name
            json.dump(payload, temporary, indent=2, sort_keys=sort_keys)
            temporary.write("\n")
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_name, path)
    finally:
        if temporary_name and os.path.exists(temporary_name):
            os.unlink(temporary_name)
