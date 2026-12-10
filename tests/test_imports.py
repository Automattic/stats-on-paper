import re
import tomllib
from importlib.resources import files
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_package_imports_without_gpio() -> None:
    import sop
    import sop.panels.inky
    import sop.panels.waveshare

    assert sop.__version__
    assert files("sop").joinpath("py.typed").is_file()


def test_the_version_is_bumped_everywhere_at_once() -> None:
    """Every pull request bumps the version: pyproject.toml, sop.__version__
    (sent to TRMNL), and the CHANGELOG's newest section must agree."""
    import sop

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())
    version = pyproject["project"]["version"]
    changelog = (ROOT / "CHANGELOG.md").read_text()
    newest = re.search(r"^## \[(\d+\.\d+\.\d+)\] - \d{4}-\d{2}-\d{2}$", changelog, re.M)

    assert newest is not None, "CHANGELOG.md has no dated version section"
    assert sop.__version__ == version == newest.group(1)
    assert f"\n[{version}]: https://github.com/Automattic/stats-on-paper/" in changelog
