import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.utils import (
    batched,
    clean_address,
    clean_value,
    cleanup_index,
    coerce_ints,
    csv_cell,
    format_criteria,
    in_clause,
    is_valid_tc,
    mask_tc,
    restrict_file,
    safe_filename,
    unique_path,
    write_csv,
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


class TestCleanAddress(unittest.TestCase):
    def test_empty_inputs(self):
        self.assertEqual(clean_address(None), "")
        self.assertEqual(clean_address(""), "")

    def test_removes_trailing_address_noise(self):
        self.assertEqual(
            clean_address("ATATÜRK MAH. 123 SOK. NO:5 DAİRE:3"),
            "ATATÜRK MAH. 123",
        )

    def test_three_tokens_are_left_untouched(self):
        self.assertEqual(clean_address("A B C"), "A B C")

    def test_four_tokens_keep_only_first(self):
        self.assertEqual(clean_address("A B C D"), "A")

    def test_surrounding_whitespace_is_stripped(self):
        self.assertEqual(clean_address("  A B C  "), "A B C")
        self.assertEqual(clean_address("   "), "")


class TestCleanValue(unittest.TestCase):
    def test_yok_variants(self):
        self.assertEqual(clean_value("YOK"), "")
        self.assertEqual(clean_value("Yok"), "Yok")

    def test_none_and_blank(self):
        self.assertEqual(clean_value(" None "), "")
        self.assertEqual(clean_value("   "), "")
        self.assertEqual(clean_value(None), "")

    def test_repeated_yok_words_are_empty(self):
        self.assertEqual(clean_value("YOK YOK"), "")
        self.assertEqual(clean_value("  YOK   YOK  "), "")

    def test_yok_mixed_with_other_words_is_kept(self):
        self.assertEqual(clean_value("YOK 5"), "YOK 5")
        self.assertEqual(clean_value("5 YOK"), "5 YOK")

    def test_non_string_values_are_stringified(self):
        self.assertEqual(clean_value(0), "0")
        self.assertEqual(clean_value(False), "False")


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
        self.assertEqual(csv_cell("YOK"), "")
        self.assertEqual(csv_cell(" =1 "), "'=1")


class TestRestrictFile(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "pii.csv"
        self.path.write_text("gizli", encoding="utf-8")

    def test_chmod_is_called_with_owner_only_mode(self):
        with mock.patch("src.utils.os.chmod") as chmod:
            restrict_file(self.path)
        chmod.assert_called_once_with(self.path, 0o600)

    def test_real_file_mode_is_owner_only(self):
        restrict_file(self.path)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)

    def test_chmod_errors_are_suppressed(self):
        before = stat.S_IMODE(os.stat(self.path).st_mode)
        with mock.patch("src.utils.os.chmod", side_effect=OSError("yok")) as chmod:
            restrict_file(self.path)
        chmod.assert_called_once_with(self.path, 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), before)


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

    def test_collision_adds_suffix(self):
        target = self.dir / "x.csv"
        target.write_text("ilk", encoding="utf-8")
        self.assertEqual(unique_path(target), self.dir / "x_2.csv")

        (self.dir / "x_2.csv").write_text("ikinci", encoding="utf-8")
        self.assertEqual(unique_path(target), self.dir / "x_3.csv")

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

    def test_batched_keeps_order_and_handles_edges(self):
        self.assertEqual(list(batched([1, 2, 3, 4, 5], 2)), [[1, 2], [3, 4], [5]])
        self.assertEqual(list(batched([], 2)), [])
        with self.assertRaisesRegex(ValueError, "pozitif"):
            list(batched([1], 0))

    def test_format_criteria_masks_and_filters(self):
        self.assertEqual(
            format_criteria({"TC": "12345678901", "AD": "Ali", "BAD": "x"}, allowed={"TC", "AD"}),
            "TC=123*****01, AD=***",
        )

    def test_format_criteria_empty_is_yok(self):
        self.assertEqual(format_criteria({}), "yok")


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

    def test_metadata_factory_failure_removes_csv_and_stale_sidecar(self):
        stale = Path(str(self.path) + ".meta.txt")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("eski csv", encoding="utf-8")
        stale.write_text("eski meta", encoding="utf-8")
        boom = RuntimeError("meta üretemedi")

        def factory():
            raise boom

        with self.assertRaises(RuntimeError) as raised:
            write_csv(self.path, ["h"], [["a"]], metadata_factory=factory)
        self.assertIs(raised.exception, boom)
        self.assertFalse(self.path.exists())
        self.assertFalse(stale.exists())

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


class TestCleanupIndex(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.now = 1_000_000.0

    def touch(self, name: str, age_seconds: float) -> Path:
        path = self.dir / name
        path.write_text("x", encoding="utf-8")
        os.utime(path, (self.now - age_seconds, self.now - age_seconds))
        return path

    def test_missing_directory_is_noop(self):
        self.assertEqual(cleanup_index(self.dir / "yok"), [])

    def test_orphan_metadata_is_removed_without_ttl(self):
        orphan = self.touch("eski.csv.meta.txt", 10)
        paired = self.touch("yeni.csv", 10)
        paired_meta = self.touch("yeni.csv.meta.txt", 10)
        removed = cleanup_index(self.dir, now=self.now)
        self.assertEqual(removed, [orphan])
        self.assertFalse(orphan.exists())
        self.assertTrue(paired.exists())
        self.assertTrue(paired_meta.exists())

    def test_meta_file_without_csv_name_is_removed(self):
        orphan = self.touch(".meta.txt", 10)
        self.assertEqual(cleanup_index(self.dir, now=self.now), [orphan])
        self.assertFalse(orphan.exists())

    def test_ttl_removes_csv_and_sidecar_together(self):
        old = self.touch("eski.csv", 9 * 86400)
        old_meta = self.touch("eski.csv.meta.txt", 9 * 86400)
        recent = self.touch("yeni.csv", 3600)
        recent_meta = self.touch("yeni.csv.meta.txt", 3600)
        removed = cleanup_index(self.dir, now=self.now, ttl_days=7)
        self.assertEqual(set(removed), {old, old_meta})
        self.assertFalse(old.exists())
        self.assertFalse(old_meta.exists())
        self.assertTrue(recent.exists())
        self.assertTrue(recent_meta.exists())

    def test_no_ttl_keeps_old_csv(self):
        old = self.touch("eski.csv", 100 * 86400)
        self.assertEqual(cleanup_index(self.dir, now=self.now), [])
        self.assertTrue(old.exists())

    def test_directories_and_unreadable_stats_are_skipped(self):
        (self.dir / "klasor").mkdir()
        weird = self.dir / "garip.csv"
        weird.write_text("x", encoding="utf-8")
        with mock.patch.object(Path, "stat", side_effect=OSError("izinsiz")):
            self.assertEqual(cleanup_index(self.dir, now=self.now, ttl_days=1), [])
        self.assertTrue(weird.exists())


if __name__ == "__main__":
    unittest.main()
