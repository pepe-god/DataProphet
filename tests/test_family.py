import contextlib
import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from src.models import DB_FIELDS_LIST, FAMILY_CSV_HEADER, Person
from src.services.base import WHERE_PARENTS, QueryError
from src.services.family import (
    IN_CHUNK_SIZE,
    PERSON_SELECT,
    FamilyExportError,
    FamilyService,
)
from tests import _runtime

TC_MAIN = "12345678901"
TC_MOTHER = "22345678901"
TC_FATHER = "32345678901"
TC_GM = "42345678901"
TC_GF = "52345678901"
TC_CHILD = "62345678901"
TC_SIB = "72345678901"
TC_NEPHEW = "82345678901"
TC_UNCLE = "92345678901"
TC_AUNT = "13345678901"
TC_COUSIN = "14345678901"
TC_GC = "15345678901"


def _row(tc="", ad="AD", soyad="SOYAD", annetc="", babatc="", cinsiyet="Erkek", gsm=""):
    row = {field: "" for field in DB_FIELDS_LIST}
    row.update(
        TC=tc,
        AD=ad,
        SOYAD=soyad,
        ANNETC=annetc,
        BABATC=babatc,
        CINSIYET=cinsiyet,
        GSM=gsm,
    )
    return row


class _FakeFamily(FamilyService):
    """DB'siz FamilyService: bağlantı ve sorgular sahte sonuçlarla beslenir."""

    def __init__(self):
        super().__init__()
        self.full_error = None
        self.full_rows = []
        self.full_queue = []
        self.address_rows = []
        self.address_error = None
        self.gsm_rows = []
        self.gsm_error = None
        self.calls = []

    def execute_query(self, section, query, params=()):
        self.calls.append((section, query, params))
        if section == "data109m" and self.full_error is not None:
            raise self.full_error
        if section == "ADRESSDATA":
            if self.address_error is not None:
                raise self.address_error
            return list(self.address_rows)
        if section == "GSMDATA":
            if self.gsm_error is not None:
                raise self.gsm_error
            return list(self.gsm_rows)
        if self.full_queue:
            return self.full_queue.pop(0)
        return list(self.full_rows)

    def section_calls(self, section):
        return [call for call in self.calls if call[0] == section]


class TestGetFullPerson(unittest.TestCase):
    def test_invalid_tc_returns_none_without_touching_db(self):
        service = _FakeFamily()
        for tc in ("123", "abcdefghijk", "00000000000", "", None):
            with self.subTest(tc=tc):
                self.assertIsNone(service.get_full_person(tc))
        self.assertEqual(service.calls, [])

    def test_cache_hit_returns_cached_person_without_queries(self):
        service = _FakeFamily()
        cached = Person(TC=TC_MAIN, AD="ÖNBELLEK")
        service._person_cache[TC_MAIN] = cached
        self.assertIs(service.get_full_person(TC_MAIN), cached)
        self.assertEqual(service.calls, [])

    def test_fulldata_error_raises_without_address_query(self):
        service = _FakeFamily()
        service.full_error = QueryError("[data109m] bağlantı kurulamadı: havuz yok")
        with self.assertRaises(QueryError):
            service.get_full_person(TC_MAIN)
        self.assertEqual(service.section_calls("ADRESSDATA"), [])

    def test_missing_row_returns_none_and_is_not_cached(self):
        service = _FakeFamily()
        self.assertIsNone(service.get_full_person(TC_MAIN))
        self.assertEqual(service.section_calls("ADRESSDATA"), [])
        self.assertNotIn(TC_MAIN, service._person_cache)

    def test_full_row_gets_address_and_gsm_list(self):
        service = _FakeFamily()
        service.full_rows = [_row(TC_MAIN, ad="ALİ", soyad="YILMAZ")]
        service.address_rows = [{"GUNCELADRES": "Atatürk Mah. 5. Sokak No: 12 Daire: 3"}]
        service.gsm_rows = [{"GSM": "5551112233"}, {"GSM": ""}]

        person = service.get_full_person(TC_MAIN)

        self.assertEqual(person.TC, TC_MAIN)
        self.assertEqual(person.AD, "ALİ")
        self.assertEqual(person.GUNCELADRES, "Atatürk Mah. 5. Sokak No: 12 Daire: 3")
        self.assertEqual(person.GSM_LIST, ["5551112233"])
        self.assertIs(service._person_cache[TC_MAIN], person)
        query, params = service.section_calls("data109m")[0][1:]
        self.assertIn("FROM `109m` WHERE TC = %s", query)
        self.assertEqual(params, (TC_MAIN,))
        self.assertEqual(service.section_calls("ADRESSDATA")[0][2], (TC_MAIN,))
        self.assertIn("ORDER BY ID DESC LIMIT 1", service.section_calls("ADRESSDATA")[0][1])
        self.assertEqual(service.section_calls("GSMDATA")[0][2], (TC_MAIN,))

    def test_first_full_row_and_first_address_are_used(self):
        service = _FakeFamily()
        service.full_rows = [
            _row(TC_MAIN, ad="İLK"),
            _row(TC_MAIN, ad="SON"),
        ]
        service.address_rows = [
            {"GUNCELADRES": "Birinci Mahalle Sokak No"},
            {"GUNCELADRES": "İkinci Mahalle Sokak No"},
        ]

        person = service.get_full_person(TC_MAIN)

        self.assertEqual(person.AD, "İLK")
        self.assertEqual(person.GUNCELADRES, "Birinci Mahalle Sokak No")

    def test_second_call_returns_same_instance_without_queries(self):
        service = _FakeFamily()
        service.full_rows = [_row(TC_MAIN)]
        first = service.get_full_person(TC_MAIN)
        call_count = len(service.calls)

        self.assertIs(service.get_full_person(TC_MAIN), first)
        self.assertEqual(len(service.calls), call_count)

    def test_missing_address_row_leaves_empty_defaults(self):
        service = _FakeFamily()
        service.full_rows = [_row(TC_MAIN)]
        person = service.get_full_person(TC_MAIN)
        self.assertEqual(person.GUNCELADRES, "")
        self.assertEqual(person.GSM_LIST, [])

    def test_address_lookup_error_is_logged_and_yields_empty(self):
        service = _FakeFamily()
        service.full_rows = [_row(TC_MAIN)]
        service.address_error = QueryError("adres tablosu yok")

        with self.assertLogs(level="WARNING") as logs:
            person = service.get_full_person(TC_MAIN)

        self.assertEqual(person.GUNCELADRES, "")
        self.assertIn("Adres verisi alınamadı", logs.output[0])
        self.assertIn("123*****01", logs.output[0])

    def test_batch_address_error_keeps_gsm_and_empty_addresses(self):
        service = _FakeFamily()
        service.address_error = QueryError("adres tablosu yok")
        service.gsm_rows = [{"TC": TC_MAIN, "GSM": "5551112233"}]

        with self.assertLogs(level="WARNING") as logs:
            addr_map, gsm_map = service._batch_fetch_details([TC_MAIN])

        self.assertEqual(addr_map, {})
        self.assertEqual(gsm_map[TC_MAIN], ["5551112233"])
        self.assertIn("ADRESSDATA sorgusu başarısız", logs.output[0])

    def test_address_warning_is_logged_once(self):
        service = _FakeFamily()
        service.full_rows = [_row(TC_MAIN)]
        service.address_error = QueryError("adres yok")
        with self.assertLogs(level="WARNING") as logs:
            service.get_full_person(TC_MAIN)
            service._batch_fetch_details([TC_MAIN])
        self.assertEqual(sum("Adres verisi" in line for line in logs.output), 1)

    def test_gsm_warning_is_logged_once(self):
        service = _FakeFamily()
        service.full_rows = [_row(TC_MAIN)]
        service.gsm_error = QueryError("gsm yok")
        with self.assertLogs(level="WARNING") as logs:
            service.get_full_person(TC_MAIN)
            service._batch_fetch_details([TC_MAIN])
        self.assertEqual(sum("GSM verisi" in line for line in logs.output), 1)

    def test_gsm_lookup_error_is_logged_and_yields_empty_list(self):
        service = _FakeFamily()
        service.full_rows = [_row(TC_MAIN)]
        service.gsm_error = QueryError("gsm tablosu yok")

        with self.assertLogs(level="WARNING") as logs:
            person = service.get_full_person(TC_MAIN)

        self.assertEqual(person.GSM_LIST, [])
        self.assertIn("GSM verisi alınamadı", logs.output[0])
        self.assertIn("123*****01", logs.output[0])

    def test_unexpected_gsm_error_propagates(self):
        service = _FakeFamily()
        service.full_rows = [_row(TC_MAIN)]
        service.gsm_error = RuntimeError("beklenmeyen hata")
        with self.assertRaises(RuntimeError):
            service.get_full_person(TC_MAIN)


class TestGetRelatives(unittest.TestCase):
    def test_empty_result_returns_empty_list(self):
        service = _FakeFamily()
        self.assertEqual(service.get_relatives("TC = %s", (TC_MAIN,)), [])

    def test_only_uncached_tcs_are_resolved_from_detail_tables(self):
        service = _FakeFamily()
        cached = Person(TC=TC_MAIN, AD="ÖNBELLEK")
        service._person_cache[TC_MAIN] = cached
        service.full_rows = [_row(TC_MAIN, ad="YENİ"), _row(TC_CHILD, ad="ÇOCUK")]
        service.address_rows = [{"TC": TC_CHILD, "GUNCELADRES": "Mahalle Sokak No 5"}]
        service.gsm_rows = [{"TC": TC_CHILD, "GSM": "5551112233"}]

        people = service.get_relatives("ANNETC = %s", (TC_MOTHER,))

        self.assertIs(people[0], cached)
        self.assertEqual(people[0].AD, "ÖNBELLEK")
        self.assertEqual(people[1].AD, "ÇOCUK")
        self.assertEqual(people[1].GUNCELADRES, "Mahalle Sokak No 5")
        self.assertEqual(people[1].GSM_LIST, ["5551112233"])
        for section in ("ADRESSDATA", "GSMDATA"):
            self.assertEqual(service.section_calls(section)[0][2], (TC_CHILD,))

    def test_empty_gsm_rows_are_skipped(self):
        service = _FakeFamily()
        service.full_rows = [_row(TC_CHILD)]
        service.gsm_rows = [{"TC": TC_CHILD, "GSM": ""}]
        people = service.get_relatives("TC = %s", (TC_CHILD,))
        self.assertEqual(people[0].GSM_LIST, [])

    def test_full_query_and_params_are_asserted(self):
        service = _FakeFamily()
        service.full_rows = [_row(TC_MAIN)]
        service.get_relatives("ANNETC = %s AND BABATC = %s", (TC_MOTHER, TC_FATHER))
        section, query, params = service.section_calls("data109m")[0]
        self.assertEqual(section, "data109m")
        self.assertEqual(query, f"{PERSON_SELECT} WHERE ANNETC = %s AND BABATC = %s")
        self.assertEqual(params, (TC_MOTHER, TC_FATHER))


class TestBatchFetchDetails(unittest.TestCase):
    def test_empty_input_skips_queries(self):
        service = _FakeFamily()
        self.assertEqual(service._batch_fetch_details([]), ({}, {}))
        self.assertEqual(service.calls, [])

    def test_builds_address_and_grouped_gsm_maps(self):
        service = _FakeFamily()
        tcs = [TC_MAIN, TC_CHILD]
        service.address_rows = [
            {"TC": TC_MAIN, "GUNCELADRES": "Adres 1"},
            {"TC": TC_CHILD, "GUNCELADRES": "Adres 2"},
        ]
        service.gsm_rows = [
            {"TC": TC_MAIN, "GSM": "5551112233"},
            {"TC": TC_MAIN, "GSM": "5554445566"},
            {"TC": TC_CHILD, "GSM": ""},
        ]

        addr_map, gsm_map = service._batch_fetch_details(tcs)

        self.assertEqual(addr_map, {TC_MAIN: "Adres 1", TC_CHILD: "Adres 2"})
        self.assertEqual(gsm_map, {TC_MAIN: ["5551112233", "5554445566"]})
        for section in ("ADRESSDATA", "GSMDATA"):
            query, params = service.section_calls(section)[0][1:]
            self.assertIn("IN (%s,%s)", query)
            self.assertEqual(params, (TC_MAIN, TC_CHILD))

    def test_duplicate_tc_keeps_latest_address(self):
        service = _FakeFamily()
        service.address_rows = [
            {"TC": TC_MAIN, "GUNCELADRES": "Yeni adres"},
            {"TC": TC_MAIN, "GUNCELADRES": "Eski adres"},
        ]

        addr_map, _ = service._batch_fetch_details([TC_MAIN])

        self.assertEqual(addr_map, {TC_MAIN: "Yeni adres"})
        query = service.section_calls("ADRESSDATA")[0][1]
        self.assertIn("ORDER BY TC, ID DESC", query)

    def test_large_tc_list_is_chunked(self):
        service = _FakeFamily()
        tcs = [f"1{i:010d}" for i in range(IN_CHUNK_SIZE * 2 + 7)]
        addr_map, gsm_map = service._batch_fetch_details(tcs)
        self.assertEqual((addr_map, gsm_map), ({}, {}))
        for section in ("ADRESSDATA", "GSMDATA"):
            params = [call[2] for call in service.section_calls(section)]
            self.assertEqual([len(values) for values in params], [IN_CHUNK_SIZE] * 2 + [7])

    def test_integer_tc_rows_use_string_keys(self):
        service = _FakeFamily()
        service.address_rows = [{"TC": int(TC_MAIN), "GUNCELADRES": "Adres"}]
        service.gsm_rows = [{"TC": int(TC_MAIN), "GSM": "555"}]
        addr_map, gsm_map = service._batch_fetch_details([TC_MAIN])
        self.assertEqual(addr_map, {TC_MAIN: "Adres"})
        self.assertEqual(gsm_map, {TC_MAIN: ["555"]})


class TestFetchAncestors(unittest.TestCase):
    def test_no_valid_parent_tcs_returns_empty_without_query(self):
        service = _FakeFamily()
        main = Person(TC=TC_MAIN, ANNETC="ABC", BABATC="")
        self.assertEqual(service._fetch_ancestors(main), [])
        self.assertEqual(service.section_calls("data109m"), [])

    def test_invalid_parent_tc_is_skipped(self):
        service = _FakeFamily()
        service.full_queue = [[_row(TC_FATHER, ad="BABA")]]
        main = Person(TC=TC_MAIN, ANNETC="ABC", BABATC=TC_FATHER)

        entries = service._fetch_ancestors(main)

        self.assertEqual([label for label, _ in entries], ["Baba"])
        self.assertEqual(entries[0][1].AD, "BABA")
        self.assertEqual(service.section_calls("data109m")[0][2], (TC_FATHER,))

    def test_mother_father_and_grandparent_labels(self):
        service = _FakeFamily()
        cached_father = Person(TC=TC_FATHER, AD="ÖNBELLEK")
        service._person_cache[TC_FATHER] = cached_father
        service.full_queue = [
            [
                _row(TC_MOTHER, annetc=TC_GM, babatc=TC_GF),
                _row(TC_FATHER),
            ],
            [
                _row(TC_GM, cinsiyet="Kız"),
                _row(TC_GF),
            ],
        ]
        service.address_rows = [{"TC": TC_GM, "GUNCELADRES": "Mahalle Sokak No 5"}]
        service.gsm_rows = [{"TC": TC_GM, "GSM": "5551112233"}]
        main = Person(TC=TC_MAIN, ANNETC=TC_MOTHER, BABATC=TC_FATHER)

        entries = service._fetch_ancestors(main)

        self.assertEqual(
            [label for label, _ in entries],
            ["Anne", "Anneanne(Anne)", "Dede(Anne)", "Baba"],
        )
        self.assertEqual([p.TC for _, p in entries], [TC_MOTHER, TC_GM, TC_GF, TC_FATHER])
        grandparent = entries[1][1]
        self.assertEqual(grandparent.GUNCELADRES, "Mahalle Sokak No 5")
        self.assertEqual(grandparent.GSM_LIST, ["5551112233"])
        self.assertIs(entries[3][1], cached_father)
        self.assertEqual(entries[3][1].AD, "ÖNBELLEK")
        self.assertEqual(service.section_calls("ADRESSDATA")[0][2], (TC_MOTHER, TC_GM, TC_GF))

    def test_fathers_mother_is_babaanne(self):
        service = _FakeFamily()
        service.full_queue = [
            [_row(TC_FATHER, annetc=TC_GM, babatc=TC_GF)],
            [_row(TC_GM), _row(TC_GF)],
        ]
        main = Person(TC=TC_MAIN, BABATC=TC_FATHER)

        entries = service._fetch_ancestors(main)

        self.assertEqual(
            [label for label, _ in entries],
            ["Baba", "Babaanne(Baba)", "Dede(Baba)"],
        )

    def test_parents_fetched_once_and_only_missing_grandparents_queried(self):
        service = _FakeFamily()
        service.full_queue = [
            [_row(TC_MOTHER, annetc=TC_GM, babatc=TC_GF), _row(TC_FATHER)],
            [_row(TC_GM), _row(TC_GF)],
        ]
        main = Person(TC=TC_MAIN, ANNETC=TC_MOTHER, BABATC=TC_FATHER)

        service._fetch_ancestors(main)

        full_calls = service.section_calls("data109m")
        self.assertEqual(len(full_calls), 2)
        self.assertEqual(full_calls[0][1], f"{PERSON_SELECT} WHERE TC IN (%s,%s)")
        self.assertEqual(full_calls[0][2], (TC_MOTHER, TC_FATHER))
        self.assertEqual(full_calls[1][1], f"{PERSON_SELECT} WHERE TC IN (%s,%s)")
        self.assertEqual(full_calls[1][2], (TC_GM, TC_GF))

    def test_missing_parent_row_is_skipped(self):
        service = _FakeFamily()
        service.full_queue = [[_row(TC_FATHER, ad="BABA")]]
        main = Person(TC=TC_MAIN, ANNETC=TC_MOTHER, BABATC=TC_FATHER)

        entries = service._fetch_ancestors(main)

        self.assertEqual([label for label, _ in entries], ["Baba"])
        self.assertEqual(entries[0][1].AD, "BABA")

    def test_missing_parent_row_yields_no_grandparents(self):
        service = _FakeFamily()
        service.full_queue = [[_row(TC_MOTHER)]]
        main = Person(TC=TC_MAIN, ANNETC=TC_MOTHER, BABATC=TC_FATHER)

        entries = service._fetch_ancestors(main)

        self.assertEqual([label for label, _ in entries], ["Anne"])

    def test_duplicate_tcs_are_deduplicated_in_in_clauses(self):
        service = _FakeFamily()
        service.full_queue = [
            [_row(TC_MOTHER, annetc=TC_GM, babatc=TC_GF)],
            [_row(TC_GM), _row(TC_GF)],
        ]
        main = Person(TC=TC_MAIN, ANNETC=TC_MOTHER, BABATC=TC_MOTHER)

        entries = service._fetch_ancestors(main)

        self.assertEqual(
            [label for label, _ in entries],
            ["Anne", "Anneanne(Anne)", "Dede(Anne)", "Baba", "Babaanne(Baba)", "Dede(Baba)"],
        )
        full_calls = service.section_calls("data109m")
        self.assertEqual([c[2] for c in full_calls], [(TC_MOTHER,), (TC_GM, TC_GF)])

    def test_valid_grandparent_absent_from_person_map_is_skipped(self):
        service = _FakeFamily()
        service.full_queue = [
            [_row(TC_MOTHER, annetc=TC_GM)],
            [],
        ]
        main = Person(TC=TC_MAIN, ANNETC=TC_MOTHER)

        entries = service._fetch_ancestors(main)

        self.assertEqual([label for label, _ in entries], ["Anne"])
        self.assertEqual(service.section_calls("data109m")[1][2], (TC_GM,))

    def test_invalid_grandparent_tcs_are_not_queried(self):
        service = _FakeFamily()
        service.full_queue = [[_row(TC_MOTHER, annetc="ABC", babatc="")]]
        main = Person(TC=TC_MAIN, ANNETC=TC_MOTHER)

        entries = service._fetch_ancestors(main)

        self.assertEqual([label for label, _ in entries], ["Anne"])
        self.assertEqual(len(service.section_calls("data109m")), 1)


class TestGetChildrenByParents(unittest.TestCase):
    def test_empty_input_returns_empty_dict_without_query(self):
        service = _FakeFamily()
        self.assertEqual(service._get_children_by_parents([]), {})
        self.assertEqual(service.calls, [])

    def test_groups_children_by_mother_then_father(self):
        service = _FakeFamily()
        service.full_rows = [
            _row(TC_CHILD, annetc=TC_MOTHER),
            _row(TC_GC, babatc=TC_FATHER),
            _row(TC_NEPHEW, annetc=TC_MOTHER, babatc=TC_FATHER),
        ]

        grouped = service._get_children_by_parents([TC_MOTHER, TC_FATHER])

        self.assertEqual(
            {tc: [p.TC for p in people] for tc, people in grouped.items()},
            {
                TC_MOTHER: [TC_CHILD, TC_NEPHEW],
                TC_FATHER: [TC_GC, TC_NEPHEW],
            },
        )
        query, params = service.section_calls("data109m")[0][1:]
        self.assertIn("ANNETC IN (%s,%s) OR BABATC IN (%s,%s)", query)
        self.assertEqual(params, (TC_MOTHER, TC_FATHER, TC_MOTHER, TC_FATHER))

    def test_large_parent_list_is_chunked_and_deduplicated(self):
        service = _FakeFamily()
        parents = [f"2{i:010d}" for i in range(IN_CHUNK_SIZE + 3)]
        grouped = service._get_children_by_parents([*parents, parents[0]])
        self.assertEqual(grouped, {})
        params = [call[2] for call in service.section_calls("data109m")]
        self.assertEqual([len(values) for values in params], [IN_CHUNK_SIZE * 2, 6])

    def test_child_is_not_duplicated_across_chunks(self):
        service = _FakeFamily()
        service.full_rows = [_row(TC_NEPHEW, annetc=TC_MOTHER, babatc=TC_FATHER)]

        with patch("src.services.family.IN_CHUNK_SIZE", 1):
            grouped = service._get_children_by_parents([TC_MOTHER, TC_FATHER])

        self.assertEqual(
            {tc: [p.TC for p in people] for tc, people in grouped.items()},
            {TC_MOTHER: [TC_NEPHEW], TC_FATHER: [TC_NEPHEW]},
        )

    def test_cached_child_is_reused(self):
        service = _FakeFamily()
        cached = Person(TC=TC_CHILD, AD="ÖNBELLEK", ANNETC=TC_MOTHER)
        service._person_cache[TC_CHILD] = cached
        service.full_rows = [_row(TC_CHILD, annetc=TC_MOTHER)]

        grouped = service._get_children_by_parents([TC_MOTHER])

        self.assertIs(grouped[TC_MOTHER][0], cached)
        self.assertEqual(service.section_calls("ADRESSDATA"), [])

    def test_gsm_query_failure_keeps_address_map(self):
        service = _FakeFamily()
        service.address_rows = [{"TC": TC_MAIN, "GUNCELADRES": "Adres 1"}]
        service.gsm_error = QueryError("gsm tablosu yok")
        addr_map, gsm_map = service._batch_fetch_details([TC_MAIN])
        self.assertEqual(addr_map, {TC_MAIN: "Adres 1"})
        self.assertEqual(gsm_map, {})
        self.assertTrue(any(call[0] == "GSMDATA" for call in service.calls))

    def test_unexpected_batch_gsm_error_propagates(self):
        service = _FakeFamily()
        service.gsm_error = RuntimeError("beklenmeyen hata")
        with self.assertRaises(RuntimeError):
            service._batch_fetch_details([TC_MAIN])


class TestResolvePerson(unittest.TestCase):
    def test_defaults_when_maps_have_no_entry(self):
        service = _FakeFamily()
        person = service._resolve_person(_row(TC_MAIN), {}, {})
        self.assertEqual(person.GUNCELADRES, "")
        self.assertEqual(person.GSM_LIST, [])
        self.assertIs(service._person_cache[TC_MAIN], person)

    def test_maps_are_applied(self):
        service = _FakeFamily()
        person = service._resolve_person(
            _row(TC_MAIN),
            {TC_MAIN: "Mahalle Sokak No 5"},
            {TC_MAIN: ["5551112233"]},
        )
        self.assertEqual(person.GUNCELADRES, "Mahalle Sokak No 5")
        self.assertEqual(person.GSM_LIST, ["5551112233"])

    def test_cache_wins_over_new_maps(self):
        service = _FakeFamily()
        aux = {}
        first = service._resolve_person(_row(TC_MAIN), {TC_MAIN: "Eski"}, aux)
        second = service._resolve_person(
            _row(TC_MAIN, ad="YENİ"), {TC_MAIN: "Yeni"}, {TC_MAIN: ["555"]}
        )
        self.assertIs(second, first)
        self.assertEqual(second.AD, "AD")
        self.assertEqual(second.GUNCELADRES, "Eski")
        self.assertEqual(second.GSM_LIST, [])


class TestMaterializeOne(unittest.TestCase):
    def test_stores_address_and_caches_person(self):
        service = _FakeFamily()
        person = service._materialize_one(_row(TC_MAIN), "Mahalle Sokak No 5", ["555"])
        self.assertEqual(person.GUNCELADRES, "Mahalle Sokak No 5")
        self.assertEqual(person.GSM_LIST, ["555"])
        self.assertIs(service._person_cache[TC_MAIN], person)

    def test_cached_person_wins_over_new_row(self):
        service = _FakeFamily()
        first = service._materialize_one(_row(TC_MAIN, ad="İLK"), "Eski", [])
        second = service._materialize_one(_row(TC_MAIN, ad="YENİ"), "Yeni", ["555"])
        self.assertIs(second, first)
        self.assertEqual(second.AD, "İLK")

    def test_full_person_and_resolve_share_cache(self):
        service = _FakeFamily()
        service.full_rows = [_row(TC_MAIN, ad="TAM")]
        full = service.get_full_person(TC_MAIN)
        resolved = service._resolve_person(_row(TC_MAIN, ad="ÇÖZÜM"), {}, {})
        self.assertIs(resolved, full)
        self.assertEqual(resolved.AD, "TAM")


class TestAddSiblings(unittest.TestCase):
    def test_no_criteria_returns_empty_without_query(self):
        service = _FakeFamily()
        service.get_relatives = Mock()
        person = Person(TC=TC_MAIN, ANNETC="", BABATC="")
        self.assertEqual(service._add_siblings(person), [])
        service.get_relatives.assert_not_called()

    def test_no_siblings_returns_empty(self):
        service = _FakeFamily()
        service.get_relatives = Mock(return_value=[])
        person = Person(TC=TC_MAIN, ANNETC=TC_MOTHER)
        self.assertEqual(service._add_siblings(person), [])

    def test_sibling_labels_gender_and_nephew(self):
        service = _FakeFamily()
        brother = Person(TC=TC_SIB, ANNETC=TC_MOTHER, BABATC=TC_FATHER, CINSIYET=_runtime("Erkek"))
        sister = Person(TC=TC_AUNT, ANNETC=TC_COUSIN, BABATC=TC_FATHER, CINSIYET=_runtime("Kız"))
        nephew = Person(TC=TC_NEPHEW)
        service.get_relatives = Mock(return_value=[brother, sister])
        service._get_children_by_parents = Mock(return_value={TC_SIB: [nephew]})
        person = Person(TC=TC_MAIN, ANNETC=TC_MOTHER, BABATC=TC_FATHER)

        entries = service._add_siblings(person)

        self.assertEqual(
            [label for label, _ in entries],
            ["Erkek Kardeş", "Yeğen", "Kız Kardeş (Üvey)"],
        )
        self.assertIs(entries[1][1], nephew)
        service._get_children_by_parents.assert_called_once_with([TC_SIB, TC_AUNT])
        self.assertEqual(service.get_relatives.call_args[1], {})

    def test_step_flag_compares_parent_values_not_identity(self):
        service = FamilyService()
        person = Person(TC=TC_MAIN, ANNETC=TC_MOTHER, BABATC=TC_FATHER)
        same_father = Person(
            TC=TC_SIB, ANNETC=TC_MOTHER, BABATC=_runtime(TC_FATHER), CINSIYET=_runtime("Erkek")
        )
        high_father = Person(
            TC=TC_GC, ANNETC=TC_MOTHER, BABATC="99999999999", CINSIYET=_runtime("Erkek")
        )
        low_father = Person(
            TC=TC_CHILD, ANNETC=TC_MOTHER, BABATC="11111111111", CINSIYET=_runtime("Erkek")
        )
        same_mother = Person(
            TC=TC_SIB, ANNETC=_runtime(TC_MOTHER), BABATC=TC_FATHER, CINSIYET=_runtime("Erkek")
        )
        high_mother = Person(
            TC=TC_GC, ANNETC="99999999999", BABATC=TC_FATHER, CINSIYET=_runtime("Erkek")
        )
        low_mother = Person(
            TC=TC_CHILD, ANNETC="11111111111", BABATC=TC_FATHER, CINSIYET=_runtime("Erkek")
        )

        self.assertEqual(service._sibling_label(same_father, person), "Erkek Kardeş")
        self.assertEqual(service._sibling_label(high_father, person), "Erkek Kardeş (Üvey)")
        self.assertEqual(service._sibling_label(low_father, person), "Erkek Kardeş (Üvey)")
        self.assertEqual(service._sibling_label(same_mother, person), "Erkek Kardeş")
        self.assertEqual(service._sibling_label(high_mother, person), "Erkek Kardeş (Üvey)")
        self.assertEqual(service._sibling_label(low_mother, person), "Erkek Kardeş (Üvey)")

    def test_unknown_gender_is_not_treated_as_male(self):
        service = FamilyService()
        person = Person(TC=TC_MAIN, ANNETC=TC_MOTHER, BABATC=TC_FATHER)
        sibling = Person(TC=TC_SIB, ANNETC=TC_MOTHER, BABATC=TC_FATHER, CINSIYET="Bilinmiyor")
        self.assertEqual(service._sibling_label(sibling, person), "Kız Kardeş")


class TestAddChildren(unittest.TestCase):
    def test_invalid_tc_returns_empty_without_query(self):
        service = _FakeFamily()
        service.get_relatives = Mock()
        self.assertEqual(service._add_children(Person(TC="ABC")), [])
        service.get_relatives.assert_not_called()

    def test_no_children_returns_empty(self):
        service = _FakeFamily()
        service.get_relatives = Mock(return_value=[])
        self.assertEqual(service._add_children(Person(TC=TC_MAIN)), [])

    def test_children_and_grandchildren_labels(self):
        service = _FakeFamily()
        son = Person(TC=TC_CHILD, AD="OĞUL", SOYAD="YILMAZ", CINSIYET=_runtime("Erkek"))
        daughter = Person(TC=TC_GC, AD="KIZ", SOYAD="YILMAZ", CINSIYET=_runtime("Kız"))
        grandchild = Person(TC=TC_NEPHEW)
        service.get_relatives = Mock(return_value=[son, daughter])
        service._get_children_by_parents = Mock(return_value={TC_CHILD: [grandchild]})

        entries = service._add_children(Person(TC=TC_MAIN))

        self.assertEqual(
            [label for label, _ in entries],
            ["Oğlu", "OĞUL YILMAZ'in Çocuğu", "Kızı"],
        )
        self.assertIs(entries[1][1], grandchild)
        service.get_relatives.assert_called_once_with(WHERE_PARENTS, (TC_MAIN, TC_MAIN))
        service._get_children_by_parents.assert_called_once_with([TC_CHILD, TC_GC])

    def test_unknown_gender_is_not_treated_as_son(self):
        service = _FakeFamily()
        service.get_relatives = Mock(return_value=[Person(TC=TC_CHILD, CINSIYET="Bilinmiyor")])
        service._get_children_by_parents = Mock(return_value={})
        entries = service._add_children(Person(TC=TC_MAIN))
        self.assertEqual([label for label, _ in entries], ["Kızı"])


class TestExtendedLabel(unittest.TestCase):
    def test_labels_depend_on_parent_side_and_gender(self):
        service = FamilyService()
        cases = [
            (_runtime("Baba"), _runtime("Erkek"), "Amca"),
            (_runtime("Baba"), _runtime("Kız"), "Hala"),
            (_runtime("Anne"), _runtime("Erkek"), "Dayı"),
            (_runtime("Anne"), _runtime("Kız"), "Teyze"),
            ("Baba", "Bilinmiyor", "Hala"),
            ("Anne", "Bilinmiyor", "Teyze"),
            ("Dede", "Erkek", "Dayı"),
        ]
        for p_label, gender, expected in cases:
            with self.subTest(p_label=p_label, gender=gender):
                self.assertEqual(service._get_extended_label(p_label, gender), expected)


class TestAddExtended(unittest.TestCase):
    def test_missing_parent_returns_empty(self):
        service = _FakeFamily()
        service.get_full_person = Mock(return_value=None)
        self.assertEqual(service._add_extended(TC_MOTHER, "Anne"), [])
        service.get_full_person.assert_called_once_with(TC_MOTHER)

    def test_parent_without_criteria_returns_empty(self):
        service = _FakeFamily()
        service.get_full_person = Mock(return_value=Person(TC=TC_MOTHER))
        service.get_relatives = Mock()
        self.assertEqual(service._add_extended(TC_MOTHER, "Anne"), [])
        service.get_relatives.assert_not_called()

    def test_no_relatives_returns_empty(self):
        service = _FakeFamily()
        service.get_full_person = Mock(
            return_value=Person(TC=TC_MOTHER, ANNETC=TC_GM, BABATC=TC_GF)
        )
        service.get_relatives = Mock(return_value=[])
        self.assertEqual(service._add_extended(TC_MOTHER, "Anne"), [])

    def test_relatives_and_cousins_get_side_labels(self):
        service = _FakeFamily()
        parent = Person(TC=TC_MOTHER, ANNETC=TC_GM, BABATC=TC_GF)
        uncle = Person(TC=TC_UNCLE, CINSIYET="Erkek")
        aunt = Person(TC=TC_AUNT, CINSIYET="Kız")
        cousin = Person(TC=TC_COUSIN)
        service.get_full_person = Mock(return_value=parent)
        service.get_relatives = Mock(return_value=[uncle, aunt])
        service._get_children_by_parents = Mock(return_value={TC_UNCLE: [cousin]})

        for p_label, expected in (
            ("Anne", ["Dayı", "Kuzen", "Teyze"]),
            ("Baba", ["Amca", "Kuzen", "Hala"]),
        ):
            with self.subTest(p_label=p_label):
                service._get_children_by_parents.reset_mock()
                entries = service._add_extended(TC_MOTHER, p_label)
                self.assertEqual([label for label, _ in entries], expected)
                self.assertIs(entries[1][1], cousin)
                service._get_children_by_parents.assert_called_once_with([TC_UNCLE, TC_AUNT])


_TREE_PART_DEFAULTS = {
    "get_full_person": {"return_value": None},
    "_fetch_ancestors": {"return_value": []},
    "_add_siblings": {"return_value": []},
    "_add_children": {"return_value": []},
    "_add_extended": {"return_value": []},
}


@contextlib.contextmanager
def _patch_tree_parts(service, **overrides):
    """Sahte generate_tree bağımlılıkları; override'lar patch.object kwargs'ıdır."""
    parts = dict(_TREE_PART_DEFAULTS)
    parts.update(overrides)
    with contextlib.ExitStack() as stack:
        mocks = {
            name: stack.enter_context(patch.object(service, name, **kwargs))
            for name, kwargs in parts.items()
        }
        yield mocks


class TestGenerateTree(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def _patch_index(self):
        for target, kwargs in (
            ("src.services.family.INDEX_DIR", {"new": self.tmp}),
            ("src.services.family.ensure_index_dir", {"return_value": self.tmp}),
        ):
            patcher = patch(target, **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_missing_person_returns_not_found(self):
        service = _FakeFamily()
        with patch.object(service, "get_full_person", return_value=None):
            self.assertEqual(service.generate_tree(TC_MAIN), "Kayıt bulunamadı.")

    def test_success_writes_csv_with_categories(self):
        service = _FakeFamily()
        self._patch_index()
        main = Person(TC=TC_MAIN, AD="ALİ", SOYAD="YILMAZ", GSM="555", GSM_LIST=["555", "666"])
        mother = Person(TC=TC_MOTHER, AD="AYŞE")
        father = Person(TC=TC_FATHER, AD="MEHMET")
        grandma = Person(TC=TC_GM, AD="FATMA")
        sibling = Person(TC=TC_SIB)
        child = Person(TC=TC_CHILD)
        mother_uncle = Person(TC=TC_UNCLE, AD="DAYI", SOYAD="ANNE", CINSIYET="Erkek")
        father_uncle = Person(TC=TC_UNCLE, AD="AMCA", SOYAD="BABA", CINSIYET="Erkek")

        def extended(p_tc, p_label):
            if p_label == "Anne":
                return [("Dayı", mother_uncle)]
            return [("Amca", father_uncle)]

        with _patch_tree_parts(
            service,
            get_full_person={"return_value": main},
            _fetch_ancestors={
                "return_value": [
                    ("Anne", mother),
                    ("Baba", father),
                    ("Anneanne(Anne)", grandma),
                ]
            },
            _add_siblings={"return_value": [("Erkek Kardeş", sibling)]},
            _add_children={"return_value": [("Oğlu", child)]},
            _add_extended={"side_effect": extended},
        ) as parts:
            result = service.generate_tree(TC_MAIN)
        parts["_add_extended"].assert_has_calls([call(TC_MOTHER, "Anne"), call(TC_FATHER, "Baba")])
        self.assertEqual(parts["_add_extended"].call_count, 2)

        expected = self.tmp / "ALİ_YILMAZ.csv"
        self.assertEqual(result, f"Kaydedildi: {expected}")
        with open(expected, encoding="utf-8", newline="") as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows[0], FAMILY_CSV_HEADER)
        self.assertEqual(len(rows), 9)
        self.assertEqual(
            [row[0] for row in rows[1:]],
            [
                "Ana Kayıt",
                "Anne",
                "Baba",
                "Anneanne(Anne)",
                "Erkek Kardeş",
                "Oğlu",
                "Dayı",
                "Amca",
            ],
        )
        self.assertEqual((rows[7][1], rows[7][2], rows[7][3]), (TC_UNCLE, "DAYI", "ANNE"))
        self.assertEqual((rows[8][1], rows[8][2], rows[8][3]), (TC_UNCLE, "AMCA", "BABA"))
        self.assertEqual(rows[1][4], "555 | 666")

    def test_null_surname_does_not_become_none_in_filename(self):
        service = _FakeFamily()
        self._patch_index()
        main = Person(TC=TC_MAIN, AD="ALİ", SOYAD=None)
        with _patch_tree_parts(service, get_full_person={"return_value": main}):
            result = service.generate_tree(TC_MAIN)
        self.assertEqual(result, f"Kaydedildi: {self.tmp / 'ALİ_.csv'}")

    def test_success_passes_header_rows_and_unique_filename_to_save(self):
        service = _FakeFamily()
        self._patch_index()
        (self.tmp / "AD_SOYAD.csv").write_text("eski", encoding="utf-8")
        service._person_cache[TC_MAIN] = Person(TC=TC_MAIN, AD="ESKİ")
        saved = {}
        main = Person(TC=TC_MAIN, AD="AD", SOYAD="SOYAD")
        with (
            _patch_tree_parts(service, get_full_person={"return_value": main}) as parts,
            patch(
                "src.services.family.write_csv",
                side_effect=lambda filename, header, rows: saved.update(
                    filename=filename, header=header, rows=rows
                ),
            ),
        ):
            result = service.generate_tree(TC_MAIN)

        expected = self.tmp / "AD_SOYAD_2.csv"
        self.assertEqual(result, f"Kaydedildi: {expected}")
        self.assertEqual(saved["filename"], str(expected))
        self.assertEqual(saved["header"], FAMILY_CSV_HEADER)
        self.assertEqual(len(saved["rows"]), 1)
        self.assertEqual(saved["rows"][0][0], "Ana Kayıt")
        parts["_add_extended"].assert_not_called()
        self.assertNotIn(TC_MAIN, service._person_cache)

    def test_fetch_ancestors_error_propagates_without_csv(self):
        service = _FakeFamily()
        self._patch_index()
        main = Person(TC=TC_MAIN, AD="ALİ", SOYAD="YILMAZ")
        with (
            _patch_tree_parts(
                service,
                get_full_person={"return_value": main},
                _fetch_ancestors={"side_effect": QueryError("sorgu hatası")},
            ),
            self.assertRaises(QueryError) as ctx,
        ):
            service.generate_tree(TC_MAIN)
        self.assertIn("sorgu hatası", str(ctx.exception))
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_save_error_propagates_without_leftover_csv(self):
        service = _FakeFamily()
        self._patch_index()
        main = Person(TC=TC_MAIN, AD="ALİ", SOYAD="YILMAZ")
        with (
            _patch_tree_parts(service, get_full_person={"return_value": main}),
            patch("src.services.family.write_csv", side_effect=QueryError("disk dolu")),
            self.assertRaises(QueryError) as ctx,
        ):
            service.generate_tree(TC_MAIN)
        self.assertIn("disk dolu", str(ctx.exception))
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_success_logs_omit_person_name_and_output_path(self):
        service = _FakeFamily()
        self._patch_index()
        main = Person(TC=TC_MAIN, AD="ALİ", SOYAD="YILMAZ")
        with (
            _patch_tree_parts(service, get_full_person={"return_value": main}),
            self.assertLogs(level="INFO") as logs,
        ):
            result = service.generate_tree(TC_MAIN)
        self.assertEqual(result, f"Kaydedildi: {self.tmp / 'ALİ_YILMAZ.csv'}")
        output = "\n".join(logs.output)
        for leaked in ("ALİ", "YILMAZ", str(self.tmp), ".csv"):
            self.assertNotIn(leaked, output)

    def test_write_failure_hides_output_path_in_sanitized_error(self):
        service = _FakeFamily()
        self._patch_index()
        main = Person(TC=TC_MAIN, AD="ALİ", SOYAD="YILMAZ")
        expected = self.tmp / "ALİ_YILMAZ.csv"
        error = OSError(f"[Errno 28] No space left on device: '{expected}'")
        with (
            _patch_tree_parts(service, get_full_person={"return_value": main}),
            patch("src.services.family.write_csv", side_effect=error),
            self.assertRaises(FamilyExportError) as ctx,
        ):
            service.generate_tree(TC_MAIN)
        self.assertEqual(ctx.exception.cause_type, "OSError")
        self.assertIsNone(ctx.exception.__cause__)
        self.assertTrue(ctx.exception.__suppress_context__)
        for leaked in ("ALİ", "YILMAZ", str(expected)):
            self.assertNotIn(leaked, str(ctx.exception))
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_path_creation_failure_hides_output_path_in_sanitized_error(self):
        service = _FakeFamily()
        self._patch_index()
        main = Person(TC=TC_MAIN, AD="ALİ", SOYAD="YILMAZ")
        expected = self.tmp / "ALİ_YILMAZ.csv"
        error = OSError(f"dosya açılamadı: {expected}")
        with (
            _patch_tree_parts(service, get_full_person={"return_value": main}),
            patch("src.services.family.unique_path", side_effect=error),
            self.assertRaises(FamilyExportError) as ctx,
        ):
            service.generate_tree(TC_MAIN)
        self.assertEqual(ctx.exception.cause_type, "OSError")
        for leaked in ("ALİ", "YILMAZ", str(expected)):
            self.assertNotIn(leaked, str(ctx.exception))
        self.assertEqual(list(self.tmp.iterdir()), [])


class TestLogGsmInfo(unittest.TestCase):
    def test_logs_only_populated_sources(self):
        service = FamilyService()
        with patch("src.services.family.logging") as logger:
            service._log_gsm_info(Person())
            logger.info.assert_not_called()

            service._log_gsm_info(Person(GSM="555", GSM_LIST=[_runtime("555")]))
            self.assertEqual(logger.info.call_count, 1)

            service._log_gsm_info(Person(GSM="", GSM_LIST=["555", "666"]))
            self.assertEqual(logger.info.call_count, 2)
            self.assertIn("ek numara", logger.info.call_args[0][0])

            service._log_gsm_info(Person(GSM="600", GSM_LIST=["555"]))
            self.assertEqual(logger.info.call_count, 4)
            self.assertIn("1 ek numara", logger.info.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
