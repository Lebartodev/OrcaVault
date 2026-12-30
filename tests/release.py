"""Подготовить GitHub Release из проверенной однофайловой сборки."""

import re
import sys
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def prepare(root, tag, version, expected):
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag) or tag != f"v{version}":
        raise ValueError(f"Release tag {tag!r} does not match stable version {version}")
    dist = root / "dist"
    plugin = dist / "orcavault.py"
    data = plugin.read_bytes()
    if data != expected:
        raise ValueError("Rebuild orcavault.py from the tagged sources")
    notes = (root / "releases" / f"{tag}.md").read_text(encoding="utf-8").strip()
    if not notes:
        raise ValueError("Empty release notes")
    checksum = sha256(data).hexdigest()
    (dist / "orcavault.py.sha256").write_bytes(f"{checksum}  {plugin.name}\n".encode("ascii"))
    (dist / "notes.md").write_bytes(f"{notes}\n\n**SHA-256** `{checksum}`\n".encode("utf-8"))


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "ui"))
    from package import VERSION, bundle

    prepare(ROOT, sys.argv[1], VERSION, bundle().encode("utf-8"))
