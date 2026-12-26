"""Статическая сборка одного файла для менеджера расширений OrcaSlicer."""

import ast
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sync"))

from assets import VERSION, page

ROOT = Path(__file__).resolve().parents[1]
ENGINE = [
    "presets",
    "rules",
    "files",
    "store",
    "history",
    "transport",
    "client",
    "scheduler",
    "bridge",
    "finish",
]
PAGES = ["presenter", "adapter", "native_service", "native_runtime", "native_host"]
SHARED = {"match", "system_values", "snapshot"}


def definitions(path):
    for node in ast.parse(path.read_bytes(), str(path)).body:
        if path.stem == "adapter" and getattr(node, "name", None) not in SHARED:
            continue
        if isinstance(node, ast.ImportFrom) and node.module in ENGINE + PAGES:
            for item in node.names:
                if item.asname:
                    yield f"{item.asname} = {item.name}"
            continue
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue
        yield ast.unparse(node)


def bundle():
    parts = [
        f'''# /// script
# requires-python = ">=3.12"
# dependencies = []
# [tool.orcaslicer.plugin]
# name = "OrcaVault"
# author = "OrcaVault"
# description = "Sync selected printer, process and filament profiles using Moonraker"
# version = "{VERSION}"
# ///
'''
    ]
    for folder, modules in (("sync", ENGINE), ("ui", PAGES)):
        for module in modules:
            parts.extend(definitions(ROOT / folder / f"{module}.py"))
    source = "\n\n".join(parts).replace("__VERSION__", VERSION).replace("'__PAGE__'", repr(page())) + "\n"
    compile(source, "orcavault.py", "exec")
    return source


def build():
    target = ROOT / "dist/orcavault.py"
    target.parent.mkdir(exist_ok=True)
    target.write_text(bundle(), encoding="utf-8", newline="\n")
    print(target.name, VERSION, target.stat().st_size, "bytes")


if __name__ == "__main__":
    build()
