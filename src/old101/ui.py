import logging

from nicegui import app, run, ui
from nicegui.elements.button import Button
from nicegui.elements.input import Input
from nicegui.elements.label import Label

from ..gui import BrowserDialogs, Dialogs, IoRunner
from ..utils import is_valid_tc
from .service import SEARCH_FIELDS, Old101Service

STATUS_READY = "Hazır"


class Old101App:
    """101m arama ve soy ağacı arayüzü."""

    def __init__(
        self,
        *,
        service: Old101Service | None = None,
        io_runner: IoRunner | None = None,
        dialogs: Dialogs | None = None,
    ):
        self.service = service or Old101Service()
        self._io_runner = io_runner or run.io_bound
        self._dialogs = dialogs or BrowserDialogs()
        self._busy = False
        self._closed = False

        self.search_entries: dict[str, Input] = {}
        self.tc_entry: Input | None = None
        self.family_button: Button | None = None
        self.search_button: Button | None = None
        self.status_label: Label | None = None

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
            self.tc_entry = ui.input("TC Kimlik Numarası").classes("text-center text-h6 w-72")
            self.tc_entry.on("keydown.enter", self._on_family_click)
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

    def _set_status(self, text: str) -> None:
        if self.status_label is not None:
            self.status_label.set_text(text)

    def _set_busy(self) -> None:
        self._busy = True
        for button in (self.family_button, self.search_button):
            if button is not None:
                button.disable()

    def _set_idle(self) -> None:
        self._busy = False
        self._set_status(STATUS_READY)
        for button in (self.family_button, self.search_button):
            if button is not None:
                button.enable()

    def _notify(self, level: str, title: str, message: str) -> None:
        if not self._closed:
            getattr(self._dialogs, level)(title, message)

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
            if not self._closed:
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
            if not self._closed:
                self._set_idle()

    def destroy(self) -> None:
        self._closed = True

    def _new_client_app(self) -> Old101App:
        """Her tarayıcı istemcisi için ayrı kontrolör üretir."""
        return Old101App(service=self.service, io_runner=self._io_runner, dialogs=self._dialogs)

    def run(self, *, host: str = "127.0.0.1", port: int = 8081, show: bool = True) -> None:
        app.on_shutdown(self.destroy)
        ui.run(
            root=lambda: self._new_client_app().build(),
            host=host,
            port=port,
            reload=False,
            show=show,
            title="101 Veri Yönetim Sistemi",
            language="tr",
        )


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
    Old101App().run()
