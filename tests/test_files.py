from __future__ import annotations

import json
import stat
from pathlib import Path

import pytest

from sop.files import write_private_json


def test_a_write_replaces_the_file_whole_or_not_at_all(tmp_path: Path) -> None:
    """A failed write leaves the old file whole, private, and alone in its folder."""
    # A site's address, which names its cache file, may be 253 characters long.
    path = tmp_path / f"snapshot-{'a' * 59}.{'b' * 59}.{'c' * 59}.{'d' * 59}.json"
    assert len(path.name) == 253
    write_private_json(path, {"n": 1})

    with pytest.raises(TypeError):
        write_private_json(path, {"n": object()})

    assert json.loads(path.read_text(encoding="utf-8")) == {"n": 1}
    assert [entry.name for entry in tmp_path.iterdir()] == [path.name]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
