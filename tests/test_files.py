from __future__ import annotations

import json
import stat
from pathlib import Path

import pytest

from sop.files import write_private_json


def test_a_write_replaces_the_file_whole_or_not_at_all(tmp_path: Path) -> None:
    """The cache and the token file are rewritten in place. A write that
    fails halfway, as on a power cut or a full SD card, must leave the
    previous file whole, readable only by its owner, and no stray temporary
    file beside it."""
    path = tmp_path / "state.json"
    write_private_json(path, {"n": 1})

    with pytest.raises(TypeError):
        write_private_json(path, {"n": object()})

    assert json.loads(path.read_text(encoding="utf-8")) == {"n": 1}
    assert [entry.name for entry in tmp_path.iterdir()] == ["state.json"]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
