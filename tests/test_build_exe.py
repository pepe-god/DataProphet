import importlib.util
import io
import os
import tarfile
import tempfile
import unittest
from compression import zstd
from contextlib import contextmanager, redirect_stdout
from pathlib import Path
from unittest import mock

BUILD_SCRIPT = Path(__file__).resolve().parent.parent / "dev" / "build_exe.py"
PACKAGE_SCRIPT = Path(__file__).resolve().parent.parent / "dev" / "package_exe.py"
TEMPLATE_CONFIG = "[DEFAULT]\nhost = localhost\nuser = your_user\npassword = your_password\n"


def _load_build_script():
    spec = importlib.util.spec_from_file_location("dp_build_exe", BUILD_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_package_script():
    spec = importlib.util.spec_from_file_location("dp_package_exe", PACKAGE_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@contextmanager
def _loaded_package_script(root: Path):
    module = _load_package_script()
    with (
        mock.patch.object(module, "ROOT", root),
        mock.patch.object(module, "DIST", root / "dist"),
        mock.patch.object(module, "APP", root / "dist" / "DataProphet"),
        mock.patch.object(module, "RELEASE", root / "release"),
    ):
        yield module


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


class TestPackageConfigGuard(unittest.TestCase):
    def _prepare(self, root: Path, config_text: str | None) -> None:
        app = root / "dist" / "DataProphet"
        app.mkdir(parents=True)
        (root / "config.ini.example").write_text(TEMPLATE_CONFIG, encoding="utf-8")
        if config_text is not None:
            (app / "config.ini").write_text(config_text, encoding="utf-8")

    def test_identical_config_proceeds_and_packages(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._prepare(root, TEMPLATE_CONFIG)
            target = root / "release" / "DataProphet.tar.zst"

            def fake_tar(path: Path) -> None:
                path.write_bytes(b"archive")

            with (
                _loaded_package_script(root) as module,
                mock.patch.dict(
                    os.environ,
                    {"PACKAGE_NAME": "DataProphet.tar.zst", "PACKAGE_FORMAT": "zst"},
                ),
                mock.patch.object(module, "_tar_zst", side_effect=fake_tar) as tar_zst,
                redirect_stdout(io.StringIO()) as stdout,
            ):
                module.main()
                self.assertEqual(target.read_bytes(), b"archive")
            tar_zst.assert_called_once_with(target)
            self.assertIn("Hazır:", stdout.getvalue())

    def test_differing_config_aborts_before_packaging(self):
        secret = "s3cret-live-password"
        live_config = TEMPLATE_CONFIG.replace("your_password", secret)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._prepare(root, live_config)
            release = root / "release"
            release.mkdir()
            existing = release / "DataProphet.tar.zst"
            existing.write_bytes(b"previous-archive")
            with (
                _loaded_package_script(root) as module,
                mock.patch.dict(os.environ, {"PACKAGE_FORMAT": "zst"}),
                mock.patch.object(module, "_tar_zst") as tar_zst,
                self.assertRaises(SystemExit) as caught,
            ):
                module.main()
            message = str(caught.exception)
            self.assertIn("birebir aynı değil", message)
            self.assertIn("config.ini.example", message)
            self.assertNotIn(secret, message)
            self.assertNotIn("host =", message)
            self.assertNotIn("password =", message)
            tar_zst.assert_not_called()
            self.assertEqual(existing.read_bytes(), b"previous-archive")

    def test_missing_config_aborts_before_packaging(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._prepare(root, None)
            with (
                _loaded_package_script(root) as module,
                mock.patch.dict(os.environ, {"PACKAGE_FORMAT": "zst"}),
                mock.patch.object(module, "_tar_zst") as tar_zst,
                self.assertRaises(SystemExit) as caught,
            ):
                module.main()
            message = str(caught.exception)
            self.assertIn("bulunamadı", message)
            self.assertIn("config.ini.example", message)
            tar_zst.assert_not_called()
            self.assertFalse((root / "release").exists())

    def test_7z_format_uses_env_archive_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._prepare(root, TEMPLATE_CONFIG)
            seven_zip = root / "7z"
            seven_zip.write_bytes(b"")
            target = root / "release" / "custom.7z"

            def fake_run(command: list[str], **kwargs: object) -> mock.Mock:
                self.assertEqual(command[-1], "DataProphet")
                self.assertIn("-xr!index", command)
                self.assertEqual(kwargs["cwd"], root / "dist")
                Path(command[-2]).write_bytes(b"archive")
                return mock.Mock(returncode=0)

            with (
                _loaded_package_script(root) as module,
                mock.patch.dict(
                    os.environ,
                    {"PACKAGE_NAME": "custom.7z", "PACKAGE_FORMAT": "7Z"},
                ),
                mock.patch.object(module.shutil, "which", return_value=str(seven_zip)),
                mock.patch.object(module.subprocess, "run", side_effect=fake_run) as run,
                redirect_stdout(io.StringIO()) as stdout,
            ):
                module.main()
                self.assertEqual(target.read_bytes(), b"archive")
            run.assert_called_once()
            self.assertIn("Hazır:", stdout.getvalue())


class TestPackageArchive(unittest.TestCase):
    def test_tar_zst_excludes_index_and_keeps_config(self):
        module = _load_package_script()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "dist" / "DataProphet"
            (app / "index").mkdir(parents=True)
            (app / "config.ini").write_text(TEMPLATE_CONFIG, encoding="utf-8")
            (app / "DataProphet").write_text("binary", encoding="utf-8")
            (app / "index" / "search.csv").write_text("secret,data\n", encoding="utf-8")
            target = root / "release" / "DataProphet.tar.zst"
            target.parent.mkdir()
            with mock.patch.object(module, "APP", app):
                module._tar_zst(target)
            self.assertTrue(target.is_file())
            self.assertFalse(target.with_name("DataProphet.tar").exists())
            with zstd.open(target, "rb") as raw, tarfile.open(fileobj=raw, mode="r|") as tar:
                names = tar.getnames()
            self.assertIn("DataProphet/config.ini", names)
            self.assertIn("DataProphet/DataProphet", names)
            self.assertFalse(
                any(
                    name == "DataProphet/index" or name.startswith("DataProphet/index/")
                    for name in names
                )
            )


if __name__ == "__main__":
    unittest.main()
