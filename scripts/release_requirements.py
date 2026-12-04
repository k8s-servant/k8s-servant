"""Build the release's locked requirements file: uv.lock's export plus k8s-servant itself.

Each GitHub Release attaches k8s-servant-<version>-requirements.txt, so users can install
exactly the dependency versions CI tested, with every hash checked
(`pip install --require-hashes -r ...`). `uv export` lists the dependencies but not the
project, whose wheel and sdist only exist after the build; this script appends that line
with both files' sha256 hashes. Standard library only, so the release job needs nothing
extra.

Usage: python scripts/release_requirements.py <exported.txt> <dist-dir> <version>
"""

import hashlib
import sys
from pathlib import Path


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def release_requirements(exported: str, dist: Path, version: str) -> str:
    """Return the exported requirements followed by a hashed line for k8s-servant.

    Args:
        exported: The text of `uv export --no-emit-project`, kept unchanged.
        dist: The folder holding the built wheel and sdist.
        version: The version being released.

    Returns:
        The requirements file's text.

    Raises:
        FileNotFoundError: The wheel or the sdist for this version is missing.
    """
    files = [dist / f"k8s_servant-{version}-py3-none-any.whl", dist / f"k8s_servant-{version}.tar.gz"]
    for path in files:
        if not path.is_file():
            raise FileNotFoundError(f"missing {path}")
    hashes = " \\\n".join(f"    --hash=sha256:{_sha256(path)}" for path in files)
    body = exported.rstrip("\n")
    return f"{body}\nk8s-servant=={version} \\\n{hashes}\n"


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__.strip().splitlines()[-1], file=sys.stderr)
        return 2
    exported, dist, version = argv
    try:
        sys.stdout.write(release_requirements(Path(exported).read_text(), Path(dist), version))
    except FileNotFoundError as exc:
        print(exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
