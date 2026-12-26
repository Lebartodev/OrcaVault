"""Запуск из корня проекта через python -m unittest или python -m tests.<модуль>."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "ui"), str(ROOT / "sync")]
