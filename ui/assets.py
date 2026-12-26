"""Сборка автономной страницы и адаптера Pages из ресурсов плагина."""

import json
from pathlib import Path

from files import read
from presets import FIELDS, SYSTEM

HERE = Path(__file__).resolve().parent
PLUGIN = "orca_plugins/orcavault"
VERSION = "1.0.0-rc.10"


def page():
    locales = {k: read(HERE / "locales" / (k + ".json")) for k in ("ru", "en")}

    def source(name):
        return (HERE / name).read_text(encoding="utf-8")

    return (
        source("page.html")
        .replace("/*style*/", source("theme.css"))
        .replace("/*messages*/", json.dumps(locales, ensure_ascii=False).replace("<", "\\u003c"))
        .replace("/*script*/", source("app.js").replace("__VERSION__", VERSION))
    )


def render_plugin(root, profiles, *, installed=False):
    code = (HERE / "adapter.py").read_text(encoding="utf-8")
    code = code.replace("__VERSION__", VERSION)
    code = code.replace('"__ROOT__"', repr(root.as_posix())).replace('"__SYSTEM__"', repr(SYSTEM))
    code = code.replace('"__PROFILES__"', repr(profiles.as_posix())).replace(
        '"__INSTALLED__"', repr(installed)
    )
    code = code.replace('"__FIELDS__"', repr({k: sorted(v) for k, v in FIELDS.items()}))
    code = code.replace('"__PAGE__"', repr(page()))
    compile(code, "orcavault.py", "exec")
    return code
