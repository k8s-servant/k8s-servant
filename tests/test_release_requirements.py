"""Tests for scripts/release_requirements.py, which builds the release's locked requirements file.

The script is not part of the package, so it is loaded from its path.
"""

import hashlib
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "release_requirements.py"
spec = importlib.util.spec_from_file_location("release_requirements", SCRIPT)
release_requirements_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_requirements_module)
release_requirements = release_requirements_module.release_requirements

EXPORTED = "openai==3.63.0 \\\n    --hash=sha256:" + "a" * 64 + "\n"
WHEEL = b"wheel bytes"
SDIST = b"sdist bytes"


def make_dist(tmp_path, wheel=True, sdist=True):
    if wheel:
        (tmp_path / "k8s_servant-1.2.3-py3-none-any.whl").write_bytes(WHEEL)
    if sdist:
        (tmp_path / "k8s_servant-1.2.3.tar.gz").write_bytes(SDIST)
    return tmp_path


def test_appends_the_project_with_wheel_and_sdist_hashes(tmp_path):
    out = release_requirements(EXPORTED, make_dist(tmp_path), "1.2.3")
    assert out.endswith(
        "k8s-servant==1.2.3 \\\n"
        f"    --hash=sha256:{hashlib.sha256(WHEEL).hexdigest()} \\\n"
        f"    --hash=sha256:{hashlib.sha256(SDIST).hexdigest()}\n"
    )


def test_keeps_the_exported_lines_unchanged(tmp_path):
    assert release_requirements(EXPORTED, make_dist(tmp_path), "1.2.3").startswith(EXPORTED)


def test_a_missing_dist_file_is_an_error(tmp_path):
    with pytest.raises(FileNotFoundError, match=r"tar\.gz"):
        release_requirements(EXPORTED, make_dist(tmp_path, sdist=False), "1.2.3")


def test_the_cli_prints_the_file_and_exits_2_on_a_missing_file(tmp_path):
    exported = tmp_path / "exported.txt"
    exported.write_text(EXPORTED)
    (tmp_path / "dist").mkdir()
    dist = make_dist(tmp_path / "dist")
    ok = subprocess.run([sys.executable, SCRIPT, exported, dist, "1.2.3"], capture_output=True, text=True)
    assert ok.returncode == 0 and ok.stdout.startswith(EXPORTED) and "k8s-servant==1.2.3" in ok.stdout
    missing = subprocess.run([sys.executable, SCRIPT, exported, dist, "9.9.9"], capture_output=True, text=True)
    assert missing.returncode == 2 and "9.9.9" in missing.stderr and missing.stdout == ""
