"""Static checks of the packaging settings: pyproject.toml and the uv.lock wiring.

The package list is written out by hand, because the built-in skills are mapped in
from the chart folder (k8s_servant/_knowledge). These tests catch a new subpackage
that was never added, or skills that would be left out of the wheel. The real wheel
is built and installed in CI (the package job in .github/workflows/ci.yml). uv.lock is the
tested dependency set, so release-please, Dependabot and CI must all keep it current.
"""

import json
import re
import tomllib
from pathlib import Path

import yaml

from k8s_servant.config import CHECKOUT_KNOWLEDGE_DIR

ROOT = Path(__file__).resolve().parent.parent
SETUPTOOLS = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["setuptools"]


def test_every_subpackage_is_listed():
    found = {".".join(init.parent.relative_to(ROOT).parts) for init in (ROOT / "k8s_servant").rglob("__init__.py")}
    assert found <= set(SETUPTOOLS["packages"]), (
        f"add to [tool.setuptools] packages: {found - set(SETUPTOOLS['packages'])}"
    )


def test_the_wheel_carries_the_chart_skills():
    assert ROOT / SETUPTOOLS["package-dir"]["k8s_servant._knowledge"] == CHECKOUT_KNOWLEDGE_DIR
    assert {"k8s_servant._knowledge", "k8s_servant._knowledge.skills"} <= set(SETUPTOOLS["packages"])
    patterns = SETUPTOOLS["package-data"]["k8s_servant._knowledge.skills"]
    skills_dir = CHECKOUT_KNOWLEDGE_DIR / "skills"
    covered = {p for pattern in patterns for p in skills_dir.glob(pattern)}
    assert covered == set(skills_dir.glob("*/SKILL.md")) and covered


def test_the_pypi_page_links_only_absolute_urls():
    # PyPI shows README.pypi.md without the repository around it, so a relative link breaks.
    text = (ROOT / "README.pypi.md").read_text()
    targets = re.findall(r"\]\(([^)]+)\)|<([^>\s]+)>|src=\"([^\"]+)\"", text)
    assert targets
    for target in filter(None, (t for group in targets for t in group)):
        assert target.startswith("https://"), f"README.pypi.md: use an absolute https:// link, not {target}"


def test_release_please_bumps_the_version_inside_uv_lock():
    # uv.lock records the project's own version, so a release bump must update it too.
    config = json.loads((ROOT / "release-please-config.json").read_text())
    extra = config["packages"]["."]["extra-files"]
    assert {
        "type": "toml",
        "path": "uv.lock",
        "jsonpath": "$.package[?(@.name.value=='k8s-servant')].version",
    } in extra


def test_dependabot_updates_the_lock():
    updates = yaml.safe_load((ROOT / ".github/dependabot.yml").read_text())["updates"]
    ecosystems = [u["package-ecosystem"] for u in updates]
    assert "uv" in ecosystems and "pip" not in ecosystems


def test_the_lock_is_committed():
    assert (ROOT / "uv.lock").is_file()


def test_uv_pins_agree():
    # Dependabot does not update `uv==` pins in run lines, so they are bumped by hand;
    # this keeps CI, the image and the release on the same uv.
    files = [*(ROOT / ".github/workflows").glob("*.yml"), ROOT / "Dockerfile"]
    pins = {pin for f in files for pin in re.findall(r"\buv==([0-9][0-9.]*)", f.read_text())}
    lint = (ROOT / ".github/workflows/ci.yml").read_text()
    assert "uv lock --check" in lint
    assert len(pins) == 1, f"different uv pins: {sorted(pins)}"


def test_ci_installs_the_locked_set():
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]
    for name in ("lint", "test"):
        run = "\n".join(step.get("run", "") for step in jobs[name]["steps"])
        assert "uv export --frozen" in run and "--require-hashes" in run, name
        assert "pip install -e '.[" not in run, name


def test_dependabot_updates_transitive_pins_too():
    # By default Dependabot only bumps the dependencies named in pyproject.toml; the
    # rest of uv.lock (cryptography, urllib3, ...) would then never get security fixes.
    updates = yaml.safe_load((ROOT / ".github/dependabot.yml").read_text())["updates"]
    uv = next(u for u in updates if u["package-ecosystem"] == "uv")
    assert {"dependency-type": "all"} in uv.get("allow", [])


def test_a_rerun_of_the_release_upload_replaces_the_asset():
    # A re-run after a partial failure must not stop on "asset already exists".
    jobs = yaml.safe_load((ROOT / ".github/workflows/release-please.yml").read_text())["jobs"]
    run = "\n".join(step.get("run", "") for step in jobs["release-assets"]["steps"])
    assert "gh release upload" in run and "--clobber" in run
