"""Воспроизводимый установочный архив без локальных данных и снимков."""

import sys
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sync"))

from assets import HERE, VERSION

ROOT = HERE.parent

ENGINE = ("rules", "presets", "files", "history", "client", "store", "scheduler", "bridge", "transport")
UI = (
    "adapter.py",
    "assets.py",
    "presenter.py",
    "manage.py",
    "page.html",
    "app.js",
    "theme.css",
    "locales/ru.json",
    "locales/en.json",
)


def build():
    paths = {"README.md": ROOT / "README.md"}
    for module in ENGINE:
        key = "sync/" + module + ".py"
        paths[key] = ROOT / key
    for name in UI:
        paths["ui/" + name] = ROOT / "ui" / name
    target = ROOT / f"dist/OrcaVault-{VERSION}.zip"
    target.parent.mkdir(exist_ok=True)
    with ZipFile(target, "w") as archive:
        for name, path in paths.items():
            raw = path.read_bytes()
            if name.endswith(".py"):
                compile(raw, name, "exec")
            archive.writestr(ZipInfo(name), raw, compress_type=ZIP_DEFLATED)
    with ZipFile(target) as archive:
        if archive.testzip() or archive.namelist() != list(paths):
            raise ValueError("Повреждён ZIP")
    print(target.name, len(paths), sha256(target.read_bytes()).hexdigest().upper())


if __name__ == "__main__":
    build()
