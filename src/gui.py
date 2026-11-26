from collections.abc import Awaitable, Callable
from typing import Protocol

from nicegui import app, run, ui
from nicegui.elements.button import Button
from nicegui.elements.input import Input
from nicegui.elements.label import Label

from .database import DatabaseProvider
from .models import SEARCH_FIELDS_MAP
from .services.base import QueryError
from .services.family import FamilyService
from .services.search import SearchService
from .utils import is_valid_tc

STATUS_READY = "Hazır"
DEFAULT_RESULT_LIMIT = 500_000

IoRunner = Callable[..., Awaitable]


class Dialogs(Protocol):
    async def confirm(self, title: str, message: str) -> bool: ...

    def info(self, title: str, message: str) -> None: ...

    def warn(self, title: str, message: str) -> None: ...

    def error(self, title: str, message: str) -> None: ...


class BrowserDialogs:
    """Tarayıcıda onay/geri bildirim gösterir; testlerde taklit edilir."""

    async def confirm(self, title: str, message: str) -> bool:
        with ui.dialog() as dialog, ui.card():
            ui.label(title).classes("text-h6")
            ui.label(message).classes("whitespace-pre-line")
            with ui.row().classes("w-full justify-end"):
                ui.button("İptal", on_click=lambda: dialog.submit(False))
                ui.button("Devam", color="primary", on_click=lambda: dialog.submit(True))
        result = await dialog
        dialog.delete()
        return bool(result)

    def info(self, title: str, message: str) -> None:
        ui.notify(
            f"{title}\n{message}",
            type="positive",
            position="center",
            multi_line=True,
            close_button=True,
        )

    def warn(self, title: str, message: str) -> None:
        ui.notify(
            f"{title}\n{message}",
            type="warning",
            position="center",
            multi_line=True,
            close_button=True,
        )

    def error(self, title: str, message: str) -> None:
        ui.notify(
            f"{title}\n{message}",
            type="negative",
            position="center",
            multi_line=True,
            close_button=True,
        )


class DataProphetApp:
    """NiceGUI arayüzü ve arka plan işlerinin kontrol birimi."""

    def __init__(
        self,
        *,
        search_service: SearchService | None = None,
        family_service_factory: Callable[[], FamilyService] | None = None,
        io_runner: IoRunner | None = None,
        dialogs: Dialogs | None = None,
    ):
        self.search_service = search_service or SearchService()
        self.family_service_factory = family_service_factory or FamilyService
        self._io_runner = io_runner or run.io_bound
        self._dialogs: Dialogs = dialogs or BrowserDialogs()
        self._busy = False
        self._confirming = False
        self._active_jobs = 0
        self._closed = False

        self.search_entries: dict[str, Input] = {}
        self.limit_entry: Input | None = None
        self.family_entry: Input | None = None
        self.search_button: Button | None = None
        self.family_button: Button | None = None
        self.status_label: Label | None = None

    def build(self) -> None:
        """NiceGUI istemcisi için sayfayı kurar."""
        with ui.column().classes("w-full max-w-4xl mx-auto p-6 gap-4"):
            ui.label("DATAPROPHET").classes("text-3xl font-bold text-green-7")

            with ui.tabs() as tabs:
                search_tab = ui.tab("Gelişmiş Arama", icon="search")
                family_tab = ui.tab("Soy Ağacı Sorgula", icon="account_tree")

            with ui.tab_panels(tabs, value=search_tab).classes("w-full"):
                with ui.tab_panel(search_tab):
                    self._build_search_tab()
                with ui.tab_panel(family_tab):
                    self._build_family_tab()

            self.status_label = ui.label(STATUS_READY).classes("text-caption text-grey-7")

    def _build_search_tab(self) -> None:
        with ui.grid(columns=2).classes("w-full gap-4"):
            for label, field in SEARCH_FIELDS_MAP.items():
                self.search_entries[field] = ui.input(label=f"{label}:").classes("w-full")

        with ui.row().classes("w-full items-end gap-4"):
            self.limit_entry = ui.input("Satır sınırı:", value=str(DEFAULT_RESULT_LIMIT))
            self.limit_entry.classes("w-48")
            self.search_button = ui.button(
                "ARAMAYI BAŞLAT", on_click=self._on_search_click, icon="search"
            )

    def _build_family_tab(self) -> None:
        with ui.column().classes("w-full items-center gap-4"):
            self.family_entry = ui.input("TC KİMLİK NUMARASI").classes("text-center text-h6 w-64")
            self.family_entry.on("keydown.enter", self._on_family_click)
            self.family_button = ui.button(
                "SOY AĞACINI ÇIKAR", on_click=self._on_family_click, icon="account_tree"
            )

    def _set_status(self, text: str) -> None:
        if self.status_label is not None:
            self.status_label.set_text(text)

    def _set_busy(self) -> None:
        """İş sürerken butonları kilitler."""
        self._busy = True
        if self.search_button is not None:
            self.search_button.disable()
        if self.family_button is not None:
            self.family_button.disable()

    def _set_idle(self) -> None:
        """Son iş bitince durum çubuğunu ve butonları eski haline getirir."""
        self._busy = False
        self._set_status(STATUS_READY)
        if self.search_button is not None:
            self.search_button.enable()
        if self.family_button is not None:
            self.family_button.enable()

    def _notify(self, level: str, title: str, message: str) -> None:
        if not self._closed:
            getattr(self._dialogs, level)(title, message)

    def _finish_job(self) -> bool:
        """Aktif iş sayısını azaltır; son iş bittiyse True döner."""
        self._active_jobs = max(0, getattr(self, "_active_jobs", 0) - 1)
        return self._active_jobs == 0

    def _requested_limit(self) -> int | None:
        """Alan yoksa veya sınırsız seçildiyse None döner."""
        entry = self.limit_entry
        raw = entry.value.strip() if entry is not None else ""
        if not raw or raw.lower() in {"sınırsız", "unlimited"}:
            return None
        try:
            limit = int(raw)
        except ValueError:
            return DEFAULT_RESULT_LIMIT
        return limit if limit > 0 else None

    async def _on_search_click(self) -> None:
        if self._busy or self._confirming:
            return
        self._confirming = True
        try:
            conds: dict[str, str] = {}
            for field, entry in self.search_entries.items():
                value = entry.value.strip()
                if value:
                    conds[field] = value
            if not conds:
                return
            if any("%" in value for value in conds.values()) and not await self._dialogs.confirm(
                "Geniş Tarama",
                "Kriterlerden biri '%' içeriyor; bu tüm tabloyu tarar (108M satır).\n"
                "Devam edilsin mi?",
            ):
                return
            limit = self._requested_limit()
            if limit is None and not await self._dialogs.confirm(
                "Sınırsız Arama",
                "Satır sınırı yok; 100M+ kayıt ve yüzlerce MB CSV üretilebilir.\nDevam edilsin mi?",
            ):
                return
            if self._busy:
                return
            self._set_busy()
            self._set_status("Arama yapılıyor...")
            self._active_jobs += 1
        finally:
            self._confirming = False
        await self._run_search(conds, limit)

    async def _on_family_click(self) -> None:
        if self._busy or self._confirming:
            return
        entry = self.family_entry
        tc = entry.value.strip() if entry is not None else ""
        if not is_valid_tc(tc):
            self._notify("warn", "Hata", "Geçersiz TC Numarası!")
            return
        self._set_busy()
        self._set_status("Soy ağacı hazırlanıyor...")
        self._active_jobs += 1
        await self._run_family(tc)

    async def _run_search(self, conds: dict[str, str], limit: int | None = DEFAULT_RESULT_LIMIT):
        try:
            path, count, duration = await self._io_runner(
                self.search_service.search, conds, limit=limit
            )
            msg = f"{count} kayıt bulundu.\nSüre: {duration:.2f}s\nDosya: {path}"
            if count >= 500_000:
                msg += "\n\nDikkat: büyük sonuç kümesi, görüntüleme yavaş olabilir."
            self._notify("info", "Tamamlandı", msg)
        except Exception as exc:
            detail = str(exc)
            if isinstance(exc, QueryError):
                detail = detail.split("Sorgu:", 1)[0].strip() or "Sorgu hatası"
            self._notify("error", "Hata", f"Arama hatası: {detail}")
        finally:
            if self._finish_job() and not self._closed:
                self._set_idle()

    async def _run_family(self, tc: str) -> None:
        try:
            result = await self._io_runner(self.family_service_factory().generate_tree, tc)
            self._notify("info", "Sonuç", result)
        except Exception as exc:
            self._notify("error", "Hata", f"Soy ağacı hatası: {exc}")
        finally:
            if self._finish_job() and not self._closed:
                self._set_idle()

    def destroy(self) -> None:
        self._closed = True
        DatabaseProvider.closeall()

    def _new_client_app(self) -> DataProphetApp:
        """Her tarayıcı istemcisi için ayrı kontrolör üretir."""
        return DataProphetApp(
            search_service=self.search_service,
            family_service_factory=self.family_service_factory,
            io_runner=self._io_runner,
            dialogs=self._dialogs,
        )

    def run(self, *, host: str = "127.0.0.1", port: int = 8080, show: bool = True) -> None:
        app.on_shutdown(self.destroy)
        ui.run(
            root=lambda: self._new_client_app().build(),
            host=host,
            port=port,
            reload=False,
            show=show,
            title="DataProphet v2.0 - Crystal",
            language="tr",
        )
