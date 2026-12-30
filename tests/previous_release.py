"""Проверка обновления на доверенной предыдущей сборке с непустой очередью."""

import sys
import unittest
from pathlib import Path

from . import test_package


def main(path):
    previous = path.read_text(encoding="utf-8")

    class Upgrade(test_package.NativePackage):
        def runTest(self):
            self.check_update(previous=previous)

    result = unittest.TextTestRunner().run(unittest.TestSuite([Upgrade()]))
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
