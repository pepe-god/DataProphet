import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BUILD_SCRIPT = Path(__file__).resolve().parent.parent / "dev" / "build_exe.py"


def _load_build_script():
    spec = importlib.util.spec_from_file_location("dp_build_exe", BUILD_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestBuildFingerprint(unittest.TestCase):
    def test_fingerprint_changes_with_source_content(self):
        module = _load_build_script()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "dev").mkdir()
            for name in ("pyproject.toml", "uv.lock", "config.ini.example"):
                (root / name).write_text("", encoding="utf-8")
            (root / "dev" / "build_exe.py").write_text("", encoding="utf-8")
            (root / "dev" / "entry_data.py").write_text("", encoding="utf-8")
            source = root / "src" / "mod.py"
            source.write_text("VALUE = 1\n", encoding="utf-8")
            with mock.patch.object(module, "ROOT", root):
                first = module._fingerprint()
                source.write_text("VALUE = 2\n", encoding="utf-8")
                second = module._fingerprint()
        self.assertNotEqual(first, second)

    def test_build_command_contains_critical_flags(self):
        module = _load_build_script()
        command = module._build_command(Path("/tmp/nicegui"), clean=True)
        self.assertIn("--onedir", command)
        self.assertIn("--noconfirm", command)
        self.assertIn("--clean", command)
        self.assertIn("--exclude-module", command)
        self.assertIn("mysql.connector.plugins", command)
        self.assertIn("mysql.connector.locales", command)
        self.assertIn(str(module.ROOT / "dev" / "entry_data.py"), command)

    def test_main_builds_when_clean_is_requested(self):
        module = _load_build_script()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dist = root / "dist"
            build = root / "build"
            target = dist / "DataProphet"
            target.mkdir(parents=True)
            build.mkdir()
            stamp = build / ".fingerprint"
            stamp.write_text("same", encoding="utf-8")
            (target / "config.ini").write_text("", encoding="utf-8")
            with (
                mock.patch.object(module, "ROOT", root),
                mock.patch.object(module, "DIST", dist),
                mock.patch.object(module, "BUILD", build),
                mock.patch.object(module, "STAMP", stamp),
                mock.patch.object(module, "_fingerprint", return_value="same"),
                mock.patch.object(module, "_build_command", return_value=["true"]),
                mock.patch.object(module.subprocess, "run") as run,
                mock.patch.object(module.sys, "argv", ["build_exe.py", "--clean"]),
            ):
                module.main()
        run.assert_called_once()

    def test_build_command_without_clean_omits_clean_flag(self):
        module = _load_build_script()
        command = module._build_command(Path("/tmp/nicegui"), clean=False)
        self.assertNotIn("--clean", command)
        self.assertIn("--onedir", command)

    def test_main_skips_matching_fingerprint(self):
        module = _load_build_script()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dist = root / "dist"
            build = root / "build"
            target = dist / "DataProphet"
            target.mkdir(parents=True)
            build.mkdir()
            stamp = build / ".fingerprint"
            stamp.write_text("same", encoding="utf-8")
            with (
                mock.patch.object(module, "ROOT", root),
                mock.patch.object(module, "DIST", dist),
                mock.patch.object(module, "BUILD", build),
                mock.patch.object(module, "STAMP", stamp),
                mock.patch.object(module, "_fingerprint", return_value="same"),
                mock.patch.object(module.subprocess, "run") as run,
            ):
                module.main()
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
