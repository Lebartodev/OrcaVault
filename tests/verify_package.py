"""Проверка содержимого и автономной установки на чистом стенде, без запуска Orca."""

import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def smoke(home):
    """Отдельный интерпретатор видит только распакованный плагин и стандартную библиотеку."""
    from unittest.mock import patch

    sys.path[:0] = [str(home / "ui"), str(home / "sync")]
    from assets import VERSION, render_plugin

    data = home / "Orca"
    profiles = data / "user/default"
    profiles.mkdir(parents=True)
    config = data / "OrcaSlicer.conf"
    config.write_bytes(b"{}")
    root = data / ".orcavault"
    code = render_plugin(root, profiles, installed=True)
    compile(code, "orcavault.py", "exec")
    check(f'version = "{VERSION}"' in code and "__VERSION__" not in code, "Версия адаптера")
    check(profiles.as_posix() in code, "Путь к профилям")
    for tag in ("/*messages*/", "/*style*/", "/*script*/", "__PROFILES__", "__INSTALLED__", "__PAGE__"):
        check(tag not in code, tag)
    if sys.platform == "win32":
        import manage

        with patch.object(manage, "ensure_closed"):
            check(manage.install(data, "default") == root, "Установка")
            adapter = manage.plugin_files(root)[0]
            check(adapter.read_bytes() == code.encode("utf-8"), "Содержимое адаптера")
            manage.uninstall(root)
            check(not adapter.exists(), "Удаление")
        check(config.read_bytes() == b"{}", "Изменена конфигурация")


def main():
    sys.path[:0] = [str(ROOT / "ui"), str(ROOT / "sync")]
    from assets import VERSION

    package = ROOT / f"dist/legacy-OrcaVault-{VERSION}.zip"
    with tempfile.TemporaryDirectory() as tmp, ZipFile(package) as archive:
        target = Path(tmp).resolve()
        names = archive.namelist()
        check(not archive.testzip() and len(names) == len(set(names)) == 19, "Состав ZIP")
        for name in names:
            file = ROOT / name
            check(name == "README.md" or name.startswith(("ui/", "sync/")), name)
            check((target / name).resolve().is_relative_to(target), name)
            check(file.resolve().is_relative_to(ROOT) and archive.read(name) == file.read_bytes(), name)
        archive.extractall(target)
        subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-X", "utf8", str(Path(__file__).resolve()), "--smoke"],
            cwd=target,
            check=True,
            timeout=30,
        )
        if sys.platform == "win32":
            subprocess.run(
                [sys.executable, "-E", "-S", "-B", "-X", "utf8", "ui/manage.py", "--help"],
                cwd=target,
                check=True,
                stdout=subprocess.DEVNULL,
                timeout=30,
            )
        print(
            package.name, hashlib.sha256(package.read_bytes()).hexdigest().upper(), len(names), "files OK"
        )


if __name__ == "__main__":
    if sys.argv[1:] == ["--smoke"]:
        smoke(Path.cwd().resolve())
    else:
        main()
