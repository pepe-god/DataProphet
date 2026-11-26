import logging

from nicegui import ui
from nicegui.elements.input import Input

from ..gui import STATUS_READY, BaseApp, Dialogs, IoRunner
from ..utils import is_valid_tc
from .service import SEARCH_FIELDS, Old101Service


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
                self.search_entries[label] = ui.input(f"{label}:").classes("w-full")
        self.search_button = ui.button(
            "Detaylı Arama Yap", on_click=self._on_search_click, icon="search"
        )

    async def _on_family_click(self) -> None:
        if self._busy:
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
        if self._busy:
            return
        criteria = {
            label: entry.value
            for label, entry in self.search_entries.items()
            if entry.value.strip()
        }
        if not criteria:
            self._notify("warn", "Uyarı", "Lütfen en az bir arama kriteri girin.")
            return
        self._set_busy()
        self._set_status("Arama yapılıyor...")
        self._active_jobs += 1
        await self._run_search(criteria)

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

    async def _run_search(self, criteria: dict[str, str]) -> None:
        try:
            path, count, duration = await self._io_runner(self.service.search, criteria)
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
