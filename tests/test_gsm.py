import unittest

from src.services.gsm import GSM_BATCH, GSM_SINGLE, GsmStore


class TestGsmStore(unittest.TestCase):
    def test_sql_constants_are_exact(self):
        self.assertEqual(GSM_SINGLE, "SELECT GSM FROM `140gsm` WHERE TC = %s")
        self.assertEqual(GSM_BATCH, "SELECT TC, GSM FROM `140gsm` WHERE TC IN ({})")

    def test_for_tc_uses_query_and_caches_result(self):
        calls = []

        def run(query, params):
            calls.append((query, params))
            return [{"GSM": "555"}, {"GSM": ""}, {"GSM": "556"}]

        store = GsmStore(run)
        self.assertEqual(store.for_tc("12345678901"), ["555", "556"])
        self.assertEqual(store.for_tc("12345678901"), ["555", "556"])
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1], ("12345678901",))
        self.assertEqual(calls[0][0], GSM_SINGLE)

    def test_for_tcs_batches_and_groups_numbers(self):
        calls = []

        def run(query, params):
            calls.append((query, params))
            return [
                {"TC": "1", "GSM": "555"},
                {"TC": "1", "GSM": "556"},
                {"TC": "2", "GSM": ""},
            ]

        store = GsmStore(run)
        self.assertEqual(store.for_tcs(["1", "2"]), {"1": ["555", "556"]})
        self.assertEqual(calls[0][0], GSM_BATCH.format("%s,%s"))
        self.assertEqual(calls[0][1], ("1", "2"))

    def test_for_tcs_empty_skips_query(self):
        def run(query, params):
            raise AssertionError("sorgu çağrılmamalı")

        self.assertEqual(GsmStore(run).for_tcs([]), {})

    def test_empty_gsm_result_is_cached(self):
        calls = []

        def run(query, params):
            calls.append((query, params))
            return []

        store = GsmStore(run)
        self.assertEqual(store.for_tc("12345678901"), [])
        self.assertEqual(store.for_tc("12345678901"), [])
        self.assertEqual(calls, [(GSM_SINGLE, ("12345678901",))])


if __name__ == "__main__":
    unittest.main()
