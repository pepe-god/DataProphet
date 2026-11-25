import subprocess
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class TestOld101ImportSideEffects(unittest.TestCase):
    def _run(self, code: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-c", code],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
        )

    def test_import_adds_no_root_logging_handler(self):
        proc = self._run(
            "import logging, src.old101; "
            "raise SystemExit(0 if not logging.getLogger().handlers else 1)"
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_module_logger_has_no_handlers(self):
        proc = self._run(
            "import logging, src.old101; "
            "raise SystemExit(0 if not logging.getLogger('src.old101').handlers else 1)"
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_import_opens_no_tk_root(self):
        proc = self._run(
            "import tkinter, src.old101; "
            "raise SystemExit(0 if tkinter._default_root is None else 1)"
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
