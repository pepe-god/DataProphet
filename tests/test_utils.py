import contextlib
import os
import stat
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from src.utils import (
    META_SUFFIX,
    PART_SUFFIX,
    STALE_PART_AGE_SECONDS,
    cleanup_index,
    coerce_ints,
    csv_cell,
    format_criteria,
    in_clause,
    is_valid_tc,
    mask_tc,
    safe_filename,
    search_metadata,
    unique_path,
    write_csv,
    write_metadata,
)


class TestIsValidTc(unittest.TestCase):
    def test_eleven_digits_is_valid(self):
        self.assertTrue(is_valid_tc("12345678901"))

    def test_letters_and_wrong_length_are_invalid(self):
        self.assertFalse(is_valid_tc("1234567890A"))
        self.assertFalse(is_valid_tc("1234567890"))
        self.assertFalse(is_valid_tc("1234567890123"))
        self.assertFalse(is_valid_tc(""))
        self.assertFalse(is_valid_tc(None))

    def test_length_boundaries(self):
        self.assertFalse(is_valid_tc("1234567890"))
        self.assertTrue(is_valid_tc("12345678901"))
        self.assertFalse(is_valid_tc("123456789012"))

    def test_all_zero_is_invalid_but_other_zeros_are_valid(self):
        self.assertFalse(is_valid_tc("00000000000"))
        self.assertTrue(is_valid_tc("00000000001"))
        self.assertTrue(is_valid_tc("10000000000"))

    def test_all_zero_built_at_runtime_is_invalid(self):
        # Karşılaştırma değer üzerinden olmalı: eşit değerli farklı bir str
        # nesnesi "00000000000" ile aynı kabul edilmemeli.
        class Tcless(str):
            __slots__ = ()

        all_zero = Tcless("00000000000")
        self.assertIsNot(all_zero, "00000000000")
        self.assertFalse(is_valid_tc(all_zero))

    def test_whitespace_and_signed_values_are_invalid(self):
        self.assertFalse(is_valid_tc(" 1234567890"))
        self.assertFalse(is_valid_tc("12345678901 "))
        self.assertFalse(is_valid_tc("+1234567890"))
        self.assertFalse(is_valid_tc("-1234567890"))


class TestMaskTc(unittest.TestCase):
    def test_short_and_missing_values_are_fully_masked(self):
        self.assertEqual(mask_tc(None), "***")
        self.assertEqual(mask_tc(""), "***")
        self.assertEqual(mask_tc(0), "***")
        self.assertEqual(mask_tc("1234"), "***")

    def test_five_characters_is_the_boundary(self):
        self.assertEqual(mask_tc("12345"), "123*****45")

    def test_eleven_digit_tc(self):
        self.assertEqual(mask_tc("12345678901"), "123*****01")

    def test_non_string_values_are_masked(self):
        self.assertEqual(mask_tc(12345678901), "123*****01")


class TestCsvCell(unittest.TestCase):
    def test_every_formula_prefix_is_escaped(self):
        self.assertEqual(csv_cell("=SUM(A1)"), "'=SUM(A1)")
        self.assertEqual(csv_cell("+5"), "'+5")
        self.assertEqual(csv_cell("-5"), "'-5")
        self.assertEqual(csv_cell("@cmd"), "'@cmd")

    def test_plain_values_are_not_escaped(self):
        self.assertEqual(csv_cell("ALİ"), "ALİ")
        self.assertEqual(csv_cell("A=B"), "A=B")

    def test_value_is_cleaned_before_escaping(self):
        self.assertEqual(csv_cell(None), "")
        self.assertEqual(csv_cell(" None "), "")
        self.assertEqual(csv_cell("YOK"), "")
        self.assertEqual(csv_cell(" =1 "), "'=1")
        self.assertEqual(csv_cell(0), "0")
        self.assertEqual(csv_cell(False), "False")
        self.assertEqual(csv_cell("\u00a0"), "")

    def test_single_character_prefixes_are_escaped(self):
        for char in ("=", "+", "-", "@"):
            self.assertEqual(csv_cell(char), f"'{char}")
            self.assertEqual(csv_cell(f"  {char}  "), f"'{char}")

    def test_prefix_character_outside_first_position_is_not_escaped(self):
        self.assertEqual(csv_cell("A@B"), "A@B")
        self.assertEqual(csv_cell("5-3"), "5-3")

    def test_yok_lookalikes_are_kept(self):
        self.assertEqual(csv_cell("Yok"), "Yok")
        self.assertEqual(csv_cell("YOKSUL"), "YOKSUL")
        self.assertEqual(csv_cell("YOKYOK"), "YOKYOK")
        self.assertEqual(csv_cell("YOK YOK 5"), "YOK YOK 5")
        self.assertEqual(csv_cell("YOK, YOK"), "YOK, YOK")
        self.assertEqual(csv_cell(" YOK YOK "), "")
        self.assertEqual(csv_cell("  YOK   YOK  "), "")


class TestSafeFilename(unittest.TestCase):
    def test_replaces_path_and_control_characters(self):
        self.assertEqual(safe_filename("A/B:C"), "A_B_C")
        self.assertEqual(safe_filename("a\\b"), "a_b")
        self.assertEqual(safe_filename('a*b?c"d<e>f|g'), "a_b_c_d_e_f_g")

    def test_control_characters_are_replaced(self):
        self.assertEqual(safe_filename("a\x00b"), "a_b")
        self.assertEqual(safe_filename("a\x1fb"), "a_b")

    def test_unicode_is_preserved(self):
        self.assertEqual(safe_filename("çğıöşü.csv"), "çğıöşü.csv")

    def test_whitespace_is_stripped(self):
        self.assertEqual(safe_filename("  rapor.csv  "), "rapor.csv")

    def test_empty_name_falls_back(self):
        self.assertEqual(safe_filename(""), "dosya")
        self.assertEqual(safe_filename("   "), "dosya")

    def test_contiguous_unsafe_characters_collapse_to_one_underscore(self):
        self.assertEqual(safe_filename("///"), "_")
        self.assertEqual(safe_filename("a///b"), "a_b")
        self.assertNotEqual(safe_filename("///"), "dosya")


class TestUniquePath(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def test_free_path_is_returned_unchanged(self):
        target = self.dir / "x.csv"
        self.assertEqual(unique_path(target), target)

    def test_non_posix_branch_does_not_use_fchmod(self):
        with (
            mock.patch("src.utils._IS_POSIX", False),
            mock.patch("src.utils.os.fchmod") as fchmod,
        ):
            target = unique_path(self.dir / "x.csv")
        self.assertTrue(target.exists())
        fchmod.assert_not_called()

    def test_collision_adds_suffix(self):
        target = self.dir / "x.csv"
        target.write_text("ilk", encoding="utf-8")
        self.assertEqual(unique_path(target), self.dir / "x_2.csv")

        (self.dir / "x_2.csv").write_text("ikinci", encoding="utf-8")
        self.assertEqual(unique_path(target), self.dir / "x_3.csv")

    @unittest.skipUnless(hasattr(os, "symlink"), "symlink desteklenmiyor")
    def test_symlink_collision_is_not_followed(self):
        victim = self.dir / "hedef.csv"
        victim.write_text("dokunma", encoding="utf-8")
        target = self.dir / "x.csv"
        os.symlink(victim, target)

        reserved = unique_path(target)

        self.assertEqual(reserved, self.dir / "x_2.csv")
        self.assertTrue(reserved.exists())
        self.assertEqual(victim.read_text(encoding="utf-8"), "dokunma")

    @unittest.skipUnless(hasattr(os, "O_NOFOLLOW"), "O_NOFOLLOW desteklenmiyor")
    def test_owner_only_open_uses_no_follow_flag(self):
        with mock.patch("src.utils.os.open", wraps=os.open) as open_mock:
            unique_path(self.dir / "x.csv")
        flags = open_mock.call_args.args[1]
        self.assertTrue(flags & os.O_NOFOLLOW)

    def test_suffix_is_appended_to_stem_not_last_component(self):
        target = self.dir / "x.tar.gz"
        target.write_text("ilk", encoding="utf-8")
        self.assertEqual(unique_path(target), self.dir / "x.tar_2.gz")

    def test_suffixless_collision(self):
        target = self.dir / "rapor"
        target.write_text("ilk", encoding="utf-8")
        self.assertEqual(unique_path(target), self.dir / "rapor_2")

    def test_exhaustion_raises_after_all_candidates_taken(self):
        target = self.dir / "x.csv"
        with (
            mock.patch("src.utils._reserve", return_value=False),
            self.assertRaises(RuntimeError) as raised,
        ):
            unique_path(target)
        self.assertIn("x.csv", str(raised.exception))

    def _patch_reserve_except(self, free: Path):
        """Dosya sistemi yerine yalnız `free` adının boş olduğunu bildirir."""

        def fake_reserve(path: Path) -> bool:
            return Path(path) == free

        return mock.patch("src.utils._reserve", fake_reserve)

    def test_last_number_before_the_limit_is_a_candidate(self):
        target = self.dir / "x.csv"
        free = self.dir / "x_9999.csv"
        with self._patch_reserve_except(free):
            self.assertEqual(unique_path(target), free)

    def test_candidate_number_ten_thousand_is_never_tried(self):
        target = self.dir / "x.csv"
        with (
            self._patch_reserve_except(self.dir / "x_10000.csv"),
            self.assertRaises(RuntimeError),
        ):
            unique_path(target)

    def test_concurrent_calls_get_distinct_names(self):
        import threading

        barrier = threading.Barrier(8)
        names = []

        def allocate():
            barrier.wait()
            names.append(unique_path(self.dir / "x.csv").name)

        threads = [threading.Thread(target=allocate) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(set(names)), 8, names)


class TestSharedHelpers(unittest.TestCase):
    def test_coerce_ints_converts_only_configured_keys(self):
        self.assertEqual(
            coerce_ints({"port": "3307", "user": "x"}, "D", ValueError),
            {"port": 3307, "user": "x"},
        )

    def test_coerce_ints_reports_section_and_key(self):
        with self.assertRaisesRegex(ValueError, "'D' bölümünde port sayı değil"):
            coerce_ints({"port": "abc"}, "D", ValueError)

    def test_in_clause_placeholders_and_params(self):
        self.assertEqual(in_clause(["1", "2"]), ("%s,%s", ("1", "2")))
        self.assertEqual(in_clause([]), ("", ()))

    def test_format_criteria_masks_and_filters(self):
        self.assertEqual(
            format_criteria({"TC": "12345678901", "AD": "Ali", "BAD": "x"}, allowed={"TC", "AD"}),
            "TC=123*****01, AD=***",
        )

    def test_format_criteria_empty_is_yok(self):
        self.assertEqual(format_criteria({}), "yok")

    def test_search_metadata_builds_masked_fields(self):
        meta = search_metadata(
            {"TC": "12345678901", "AD": "Ali"},
            allowed={"TC", "AD"},
            count=2,
            duration=1.5,
        )
        self.assertEqual(meta["kriter"], "TC=123*****01, AD=***")
        self.assertEqual(meta["satir"], "2")
        self.assertEqual(meta["sure"], "1.50s")
        self.assertRegex(meta["tarih"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")


class TestWriteCsv(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "alt" / "x.csv"

    def test_rows_metadata_and_permissions(self):
        result = write_csv(self.path, ["h"], [["a"], ["b"]], metadata={"k": "v"})
        self.assertEqual(result, str(self.path))
        self.assertEqual(self.path.read_text(encoding="utf-8").splitlines(), ["h", "a", "b"])
        meta = Path(str(self.path) + ".meta.txt")
        self.assertEqual(meta.read_text(encoding="utf-8"), "k\tv\n")
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(meta.stat().st_mode), 0o600)
        self.assertFalse(self.path.with_name(f"{self.path.name}.part").exists())

    def test_metadata_factory_sees_all_rows(self):
        count = 0

        def rows():
            nonlocal count
            for value in ("a", "b", "c"):
                count += 1
                yield [value]

        write_csv(self.path, ["h"], rows(), metadata_factory=lambda: {"adet": count})
        self.assertIn("adet\t3", Path(str(self.path) + ".meta.txt").read_text(encoding="utf-8"))

    def test_partial_file_and_metadata_are_removed_on_error(self):
        def rows():
            yield ["a"]
            raise RuntimeError("disk doldu")

        with self.assertRaises(RuntimeError):
            write_csv(self.path, ["h"], rows(), metadata={"k": "v"})
        self.assertFalse(self.path.exists())
        self.assertFalse(Path(str(self.path) + ".meta.txt").exists())

    def test_metadata_factory_failure_keeps_completed_csv(self):
        stale = Path(str(self.path) + ".meta.txt")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("eski csv", encoding="utf-8")
        stale.write_text("eski meta", encoding="utf-8")
        boom = RuntimeError("meta üretemedi")

        def factory():
            raise boom

        write_csv(self.path, ["h"], [["a"]], metadata_factory=factory)
        self.assertTrue(self.path.exists())
        self.assertFalse(stale.exists())
        self.assertEqual(self.path.read_text(encoding="utf-8").splitlines(), ["h", "a"])

    def test_stale_sidecar_is_removed_on_row_failure(self):
        stale = Path(str(self.path) + ".meta.txt")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        stale.write_text("eski meta", encoding="utf-8")

        def rows():
            yield ["a"]
            raise OSError("disk doldu")

        with self.assertRaisesRegex(OSError, "disk doldu"):
            write_csv(self.path, ["h"], rows(), metadata={"k": "v"})
        self.assertFalse(self.path.exists())
        self.assertFalse(stale.exists())
        self.assertFalse(self.path.with_name(f"{self.path.name}.part").exists())

    def test_fchmod_failure_leaves_no_partial_output(self):
        with (
            mock.patch("src.utils.os.fchmod", side_effect=OSError("izinsiz")),
            self.assertRaisesRegex(OSError, "izinsiz"),
        ):
            write_csv(self.path, ["h"], [["a"]])
        self.assertFalse(self.path.exists())
        self.assertFalse(Path(f"{self.path}.meta.txt").exists())
        self.assertFalse(self.path.with_name(f"{self.path.name}.part").exists())

    def test_csv_temp_is_random_part_and_owner_only(self):
        seen: list[Path] = []
        real_replace = os.replace

        def capture(src, dst):
            source = Path(src)
            seen.append(source)
            self.assertEqual(stat.S_IMODE(source.stat().st_mode), 0o600)
            self.assertTrue(source.name.endswith(PART_SUFFIX))
            return real_replace(src, dst)

        with mock.patch("src.utils.os.replace", side_effect=capture):
            write_csv(self.path, ["h"], [["a"]])

        self.assertEqual(len(seen), 1)
        self.assertNotEqual(seen[0].name, f"{self.path.name}{PART_SUFFIX}")
        self.assertEqual(list(self.path.parent.glob(f"*{PART_SUFFIX}")), [])

    def test_interrupted_metadata_write_keeps_csv_and_removes_sidecar(self):
        stale = Path(f"{self.path}{META_SUFFIX}")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        stale.write_text("eski meta", encoding="utf-8")

        class BrokenMetadata(dict):
            def items(self):
                yield ("k", "v")
                raise OSError("disk doldu")

        with self.assertLogs(level="WARNING") as logs:
            result = write_csv(self.path, ["h"], [["a"]], metadata=BrokenMetadata(k="v"))
        self.assertEqual(result, str(self.path))
        self.assertEqual(self.path.read_text(encoding="utf-8").splitlines(), ["h", "a"])
        self.assertFalse(stale.exists())
        self.assertEqual(list(self.path.parent.glob(f"*{PART_SUFFIX}")), [])
        self.assertIn("Metadata yazılamadı", "\n".join(logs.output))

    def test_metadata_replace_failure_keeps_csv_and_removes_temp(self):
        real_replace = os.replace

        def fail_metadata_replace(src, dst):
            if str(dst).endswith(META_SUFFIX):
                raise OSError("yayınlanamadı")
            return real_replace(src, dst)

        with (
            mock.patch("src.utils.os.replace", side_effect=fail_metadata_replace),
            self.assertLogs(level="WARNING"),
        ):
            result = write_csv(self.path, ["h"], [["a"]], metadata={"k": "v"})
        self.assertEqual(result, str(self.path))
        self.assertTrue(self.path.exists())
        self.assertFalse(Path(f"{self.path}{META_SUFFIX}").exists())
        self.assertEqual(list(self.path.parent.glob(f"*{PART_SUFFIX}")), [])


class TestWriteMetadata(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.csv = self.dir / "x.csv"
        self.csv.write_text("h\na\n", encoding="utf-8")
        self.meta = Path(f"{self.csv}{META_SUFFIX}")

    @unittest.skipUnless(hasattr(os, "symlink"), "symlink desteklenmiyor")
    def test_existing_symlink_is_replaced_not_followed(self):
        target = self.dir / "hedef.txt"
        target.write_text("dokunma", encoding="utf-8")
        os.symlink(target, self.meta)
        write_metadata(self.csv, {"k": "v"})
        self.assertFalse(self.meta.is_symlink())
        self.assertEqual(self.meta.read_text(encoding="utf-8"), "k\tv\n")
        self.assertEqual(target.read_text(encoding="utf-8"), "dokunma")

    def test_temp_is_random_part_and_owner_only(self):
        seen: list[Path] = []
        real_replace = os.replace

        def capture(src, dst):
            source = Path(src)
            seen.append(source)
            self.assertEqual(source.parent, self.dir)
            self.assertEqual(stat.S_IMODE(source.stat().st_mode), 0o600)
            self.assertTrue(source.name.endswith(PART_SUFFIX))
            return real_replace(src, dst)

        with mock.patch("src.utils.os.replace", side_effect=capture):
            write_metadata(self.csv, {"k": "v"})

        self.assertEqual(len(seen), 1)
        self.assertNotEqual(seen[0].name, f"{self.meta.name}{PART_SUFFIX}")
        self.assertEqual(list(self.dir.glob(f"*{PART_SUFFIX}")), [])

    def test_failed_replace_removes_temp(self):
        with (
            mock.patch("src.utils.os.replace", side_effect=OSError("yayınlanamadı")),
            self.assertRaises(OSError),
        ):
            write_metadata(self.csv, {"k": "v"})
        self.assertFalse(self.meta.exists())
        self.assertEqual(list(self.dir.glob(f"*{PART_SUFFIX}")), [])


class TestCleanupIndex(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.now = time.time()

    def touch(self, name: str, age_seconds: float) -> Path:
        path = self.dir / name
        path.write_text("x", encoding="utf-8")
        os.utime(path, (self.now - age_seconds, self.now - age_seconds))
        return path

    def test_missing_directory_is_noop(self):
        self.assertEqual(cleanup_index(self.dir / "yok"), [])

    def test_partial_csv_is_not_touched(self):
        partial = self.touch("arama.csv.part", 10)
        self.assertEqual(cleanup_index(self.dir), [])
        self.assertTrue(partial.exists())

    def test_orphan_metadata_is_removed(self):
        orphan = self.touch("eski.csv.meta.txt", 10)
        paired = self.touch("yeni.csv", 10)
        paired_meta = self.touch("yeni.csv.meta.txt", 10)
        removed = cleanup_index(self.dir)
        self.assertEqual(removed, [orphan])
        self.assertFalse(orphan.exists())
        self.assertTrue(paired.exists())
        self.assertTrue(paired_meta.exists())

    def test_meta_is_kept_when_csv_appears_after_scan(self):
        meta = self.touch("yeni.csv.meta.txt", 10)
        real_scandir = os.scandir

        @contextlib.contextmanager
        def publish_after_snapshot(path):
            with real_scandir(path) as it:
                entries = list(it)
            (self.dir / "yeni.csv").write_text("x", encoding="utf-8")
            yield entries

        with mock.patch("src.utils.os.scandir", side_effect=publish_after_snapshot):
            removed = cleanup_index(self.dir)

        self.assertEqual(removed, [])
        self.assertTrue(meta.exists())

    def test_meta_file_without_csv_name_is_removed(self):
        orphan = self.touch(".meta.txt", 10)
        self.assertEqual(cleanup_index(self.dir), [orphan])
        self.assertFalse(orphan.exists())

    def test_old_csv_is_kept(self):
        old = self.touch("eski.csv", 100 * 86400)
        self.assertEqual(cleanup_index(self.dir), [])
        self.assertTrue(old.exists())

    def test_recent_part_is_kept(self):
        recent = self.touch("x.csv.abc.part", 10)
        self.assertEqual(cleanup_index(self.dir), [])
        self.assertTrue(recent.exists())

    def test_stale_part_is_removed(self):
        old = self.touch("x.csv.abc.part", STALE_PART_AGE_SECONDS + 60)
        self.assertEqual(cleanup_index(self.dir), [old])
        self.assertFalse(old.exists())

    def test_stale_part_unlink_failure_is_suppressed(self):
        old = self.touch("x.csv.abc.part", STALE_PART_AGE_SECONDS + 60)
        with mock.patch.object(Path, "unlink", side_effect=OSError("izin yok")):
            removed = cleanup_index(self.dir)
        self.assertEqual(removed, [])
        self.assertTrue(old.exists())

    def test_unlink_failure_is_suppressed_and_meta_remains(self):
        orphan = self.touch("eski.csv.meta.txt", 10)
        with mock.patch.object(Path, "unlink", side_effect=OSError("izin yok")):
            removed = cleanup_index(self.dir)
        self.assertEqual(removed, [])
        self.assertTrue(orphan.exists())

    def test_meta_kept_when_csv_name_is_directory(self):
        (self.dir / "dosya.csv").mkdir()
        meta = self.touch("dosya.csv.meta.txt", 10)
        self.assertEqual(cleanup_index(self.dir), [])
        self.assertTrue(meta.exists())

    def test_directories_are_skipped(self):
        (self.dir / "klasor").mkdir()
        weird = self.dir / "garip.csv"
        weird.write_text("x", encoding="utf-8")
        self.assertEqual(cleanup_index(self.dir), [])
        self.assertTrue(weird.exists())


if __name__ == "__main__":
    unittest.main()
