"""`140gsm` tablosuna tek noktadan erişim."""

from collections.abc import Callable, Sequence

from ..utils import in_clause

GSM_SINGLE = "SELECT GSM FROM `140gsm` WHERE TC = %s"
GSM_BATCH = "SELECT TC, GSM FROM `140gsm` WHERE TC IN ({})"

Query = Callable[[str, tuple], list[dict]]


def _numbers(rows: list[dict]) -> list[str]:
    return [str(row["GSM"]) for row in rows if row.get("GSM")]


class GsmStore:
    """Tekil ve toplu GSM sorgularını yürütür."""

    def __init__(self, run_query: Query):
        self._run_query = run_query

    def for_tc(self, tc: str) -> list[str]:
        return _numbers(self._run_query(GSM_SINGLE, (tc,)))

    def for_tcs(self, tcs: Sequence[str]) -> dict[str, list[str]]:
        if not tcs:
            return {}
        placeholders, params = in_clause(tcs)
        rows = self._run_query(GSM_BATCH.format(placeholders), params)
        result: dict[str, list[str]] = {}
        setdefault = result.setdefault
        for row in rows:
            tc = str(row["TC"])
            gsm = row.get("GSM")
            if gsm:
                setdefault(tc, []).append(str(gsm))
        return result
