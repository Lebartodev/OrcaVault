"""Переносимые проверки из корня проекта. Большие нагрузки и графический интерфейс запускаются отдельно."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(*args):
    print("+", *args, flush=True)
    subprocess.run(args, cwd=ROOT, check=True)


def main():
    if sys.version_info[:2] != (3, 12):
        raise SystemExit("Для CI требуется CPython 3.12")
    print("Python", sys.version.split()[0], flush=True)
    run("node", "--version")
    for folder in ("sync", "ui", "tests"):
        for path in sorted((ROOT / folder).glob("*.py")):
            compile(path.read_bytes(), str(path), "exec")
    for filename in ("ui/app.js", "tests/test_code.cjs", "tests/browser_test.cjs"):
        run("node", "--check", filename)
    run("node", "tests/test_code.cjs")

    # Для установки и обновления нужен Windows-модуль msvcrt.
    windows_only = {"test_install", "test_upgrade"}
    modules = [
        "tests." + path.stem
        for path in sorted((ROOT / "tests").glob("test_*.py"))
        if sys.platform == "win32" or path.stem not in windows_only
    ]
    if not modules:
        raise SystemExit("Не найдены тесты OrcaVault")
    run(sys.executable, "-B", "-X", "utf8", "-m", "unittest", "-f", *modules)
    run(sys.executable, "-B", "-X", "utf8", "ui/build.py", "--legacy")
    run(sys.executable, "-B", "-X", "utf8", "tests/verify_package.py")
    run(sys.executable, "-B", "-X", "utf8", "ui/build.py")


if __name__ == "__main__":
    main()
