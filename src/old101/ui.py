import logging

from nicegui import ui
from nicegui.elements.input import Input

from ..gui import STATUS_READY, BaseApp, Dialogs, IoRunner
from ..utils import is_valid_tc
from .service import SEARCH_FIELDS, Old101Service

DEFAULT_RESULT_LIMIT = 500_000


class Old101App(BaseApp):
    """101m arama ve soy ağacı arayüzü."""

    STATUS = STATUS_READY
    TITLE = "101 Veri Yönetim Sistemi"
    PORT = 8081

    def __init__(
        self,
        *,
        service: Old101Service | None = None,
        io_runner: IoRunner | None = None,
        dialogs: Dialogs | None = None,
    ):
        super().__init__(io_runner=io_runner, dialogs=dialogs)
        self.service = service or Old101Service()
        self.limit_entry: Input | None = None
        self._confirming = False

    @property
    def tc_entry(self) -> Input | None:
        return self.family_entry

    def build(self) -> None:
        with ui.column().classes("w-full max-w-3xl mx-auto p-6 gap-4"):
            ui.label("101 VERİ YÖNETİM SİSTEMİ").classes("text-3xl font-bold text-green-7")
            with ui.tabs() as tabs:
                family_tab = ui.tab("Soyağacı Oluşturucu", icon="account_tree")
                search_tab = ui.tab("Arama Motoru", icon="search")
            with ui.tab_panels(tabs, value=family_tab).classes("w-full"):
                with ui.tab_panel(family_tab):
                    self._build_family_tab()
                with ui.tab_panel(search_tab):
                    self._build_search_tab()
            self.status_label = ui.label(STATUS_READY).classes("text-caption text-grey-7")

    def _build_family_tab(self) -> None:
        with ui.column().classes("w-full items-center gap-4"):
            self.family_entry = ui.input("TC Kimlik Numarası").classes("text-center text-h6 w-72")
            self.family_entry.on("keydown.enter", self._on_family_click)
            self.family_button = ui.button(
                "Soyağacı CSV Oluştur", on_click=self._on_family_click, icon="account_tree"
            )

    def _build_search_tab(self) -> None:
        with ui.grid(columns=2).classes("w-full gap-4"):
            for label in SEARCH_FIELDS:
                entry = ui.input(f"{label}:").classes("w-full")
                entry.on("keydown.enter", self._on_search_click)
                self.search_entries[label] = entry

        with ui.row().classes("w-full items-end gap-4"):
            self.limit_entry = ui.input("Satır sınırı:", value=str(DEFAULT_RESULT_LIMIT))
            self.limit_entry.classes("w-48")
            self.limit_entry.on("keydown.enter", self._on_search_click)
        self.search_button = ui.button(
            "Detaylı Arama Yap", on_click=self._on_search_click, icon="search"
        )

    def _requested_limit(self) -> int | None:
        """Boş, 'sınırsız' veya geçersiz değer sınır yok anlamına gelir."""
        entry = self.limit_entry
        raw = entry.value.strip() if entry is not None else ""
        if not raw or raw.lower() in {"sınırsız", "unlimited"}:
            return None
        try:
            limit = int(raw)
        except ValueError:
            return None
        return limit if limit > 0 else None

    async def _on_family_click(self) -> None:
        if self._busy or self._confirming:
            return
        entry = self.tc_entry
        tc = entry.value.strip() if entry is not None else ""
        if not is_valid_tc(tc):
            self._notify("warn", "Uyarı", "Geçersiz TC kimlik numarası.")
            return
        self._set_busy()
        self._set_status("Soy ağacı hazırlanıyor...")
        self._active_jobs += 1
        await self._run_family(tc)

    async def _on_search_click(self) -> None:
        if self._busy or self._confirming:
            return
        self._confirming = True
        try:
            criteria = {
                label: entry.value
                for label, entry in self.search_entries.items()
                if entry.value.strip()
            }
            if not criteria:
                self._notify("warn", "Uyarı", "Lütfen en az bir arama kriteri girin.")
                return
            limit = self._requested_limit()
            wide = limit is None or any("%" in value for value in criteria.values())
            if wide and not await self._dialogs.confirm(
                "Geniş Tarama",
                "Kriterlerden biri '%' içeriyor veya satır sınırı yok; tüm tablo taranabilir.\n"
                "Devam edilsin mi?",
            ):
                return
            if self._busy:
                self._notify("warn", "Uyarı", "Başka bir iş sürerken arama başlatılamadı.")
                return
            self._set_busy()
            self._set_status("Arama yapılıyor...")
            self._active_jobs += 1
        finally:
            self._confirming = False
        await self._run_search(criteria, limit)

    async def _run_family(self, tc: str) -> None:
        try:
            message, count = await self._io_runner(self.service.family_tree, tc)
            if count:
                message = f"{count} kayıt yazıldı.\n{message}"
            self._notify("info", "Başarılı", message)
        except Exception as exc:
            self._notify("error", "Hata", str(exc))
        finally:
            if self._finish_job() and not self._closed:
                self._set_idle()

    async def _run_search(self, criteria: dict[str, str], limit: int | None = None) -> None:
        try:
            path, count, duration = await self._io_runner(
                self.service.search, criteria, limit=limit
            )
            self._notify(
                "info",
                "Bilgi",
                f"Sonuçlar {path} dosyasına yazıldı.\nToplam kayıt: {count}\nSüre: {duration:.2f}s",
            )
        except Exception as exc:
            self._notify("error", "Hata", str(exc))
        finally:
            if self._finish_job() and not self._closed:
                self._set_idle()

    def _new_client_app(self) -> Old101App:
        """Her tarayıcı istemcisi için ayrı kontrolör üretir."""
        return Old101App(service=self.service, io_runner=self._io_runner, dialogs=self._dialogs)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
    Old101App().run()
