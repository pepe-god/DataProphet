import logging
import os
import re
import secrets
from collections.abc import Awaitable, Callable
from typing import Literal, Protocol
from urllib.parse import unquote
from weakref import WeakSet

from nicegui import app, run, ui
from nicegui.elements.button import Button
from nicegui.elements.input import Input
from nicegui.elements.label import Label
from nicegui.elements.link import Link

from .database import DatabaseProvider
from .models import SEARCH_FIELDS_MAP
from .paths import ALLOW_REMOTE_ENV, INDEX_DIR, index_ttl_days
from .services.family import FamilyService
from .services.search import SearchService
from .utils import cleanup_index, is_valid_tc

STATUS_READY = "Hazır"
DEFAULT_RESULT_LIMIT = 500_000
SEARCH_HINT = "İpucu: Kriter veya satır sınırı alanında Enter ile aramayı başlatın."
FAMILY_HINT = "İpucu: TC alanında Enter ile soy ağacını çıkarın."

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


def _basename(path: str) -> str:
    return path.rsplit("/", 1)[-1]


def _saved_path(message: str) -> str | None:
    """Kaydedildi mesajından dosya yolunu çıkarır; yoksa None döner."""
    prefix = "Kaydedildi: "
    return message[len(prefix) :] if message.startswith(prefix) else None


def _public_result(message: str) -> str:
    """Kaydedildi mesajındaki mutlak yolu dosya adına indirger."""
    path = _saved_path(message)
    return f"Kaydedildi: {_basename(path)}" if path is not None else message


IoRunner = Callable[..., Awaitable]
NotifyLevel = Literal["positive", "negative", "warning", "info", "ongoing"]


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

    def _notify(self, title: str, message: str, level: NotifyLevel) -> None:
        ui.notify(
            f"{title}\n{message}",
            type=level,
            position="center",
            multi_line=True,
            close_button=True,
        )

    def info(self, title: str, message: str) -> None:
        self._notify(title, message, "positive")

    def warn(self, title: str, message: str) -> None:
        self._notify(title, message, "warning")

    def error(self, title: str, message: str) -> None:
        self._notify(title, message, "negative")


class BaseApp:
    """İki NiceGUI uygulamasının ortak durum ve yaşam döngüsü."""

    STATUS = STATUS_READY
    TITLE = ""
    PORT = 8080

    def __init__(self, *, io_runner: IoRunner | None = None, dialogs: Dialogs | None = None):
        self._io_runner = io_runner or run.io_bound
        self._dialogs: Dialogs = dialogs or BrowserDialogs()
        self._busy = False
        self._confirming = False
        self._active_jobs = 0
        self._closed = False

        self.search_entries: dict[str, Input] = {}
        self.family_entry: Input | None = None
        self.search_button: Button | None = None
        self.family_button: Button | None = None
        self.status_label: Label | None = None
        self.limit_entry: Input | None = None
        self.result_link: Link | None = None
        self._csv_urls: dict[str, str] = {}

    @property
    def _buttons(self) -> tuple[Button | None, Button | None]:
        return self.search_button, self.family_button

    def _set_status(self, text: str) -> None:
        if self.status_label is not None:
            self.status_label.set_text(text)

    def _set_busy(self) -> None:
        """İş sürerken butonları kilitler."""
        self._busy = True
        for button in self._buttons:
            if button is not None:
                button.disable()

    def _set_idle(self) -> None:
        """Son iş bitince durum çubuğunu ve butonları eski haline getirir."""
        self._busy = False
        self._set_status(self.STATUS)
        for button in self._buttons:
            if button is not None:
                button.enable()

    def _notify(self, level: str, title: str, message: str) -> None:
        if not self._closed:
            getattr(self._dialogs, level)(title, message)

    def _begin_confirm(self) -> bool:
        """Onay bekleyen ikinci tıklamayı engeller; kilidi alırsa True döner."""
        if self._busy or self._confirming:
            return False
        self._confirming = True
        return True

    def _release_confirm(self) -> None:
        """Onay kilidini serbest bırakır."""
        self._confirming = False

    def _begin_job(self) -> bool:
        """İş başlatır; zaten meşgulse uyarı verip False döner."""
        if self._busy:
            self._notify("warn", "Uyarı", "Başka bir iş sürerken arama başlatılamadı.")
            return False
        self._set_busy()
        return True

    def _finish_job(self) -> bool:
        """Aktif iş sayısını azaltır; son iş bittiyse True döner."""
        self._active_jobs = max(0, getattr(self, "_active_jobs", 0) - 1)
        finished = self._active_jobs == 0
        if finished and not self._closed:
            self._set_idle()
        return finished

    def _hide_csv_link(self) -> None:
        if self.result_link is not None:
            self.result_link.set_visibility(False)
        self._release_csv_routes()

    def _release_csv_routes(self) -> None:
        for url in self._csv_urls.values():
            app.remove_route(unquote(url))
        self._csv_urls.clear()

    def _offer_csv(self, path: str) -> None:
        """Başarılı işin CSV'sini tarayıcıda açılabilir bağlantı olarak sunar."""
        if self._closed or self.result_link is None:
            return
        filename = _basename(path)
        url = self._csv_urls.get(path)
        if url is None:
            url = app.add_static_file(
                local_file=path,
                url_path=f"/csv/{secrets.token_urlsafe(32)}/{filename}",
                strict=False,
                max_cache_age=0,
            )
            self._csv_urls[path] = url
        self.result_link.set_text(f"CSV'yi aç: {filename}")
        self.result_link.props["href"] = url
        self.result_link.set_visibility(True)

    def _requested_limit(self) -> int | None:
        """Alan yoksa veya sınırsız seçildiyse None döner."""
        entry = self.limit_entry
        raw = entry.value.strip() if entry is not None else ""
        if not raw or raw.lower() in {"sınırsız", "unlimited"}:
            return None
        normalized = raw.translate(str.maketrans("", "", " \u00a0\u202f"))
        if not re.fullmatch(r"[+-]?(?:\d{1,3}(?:\.\d{3})+|\d+)", normalized):
            normalized = raw
        else:
            normalized = normalized.replace(".", "")
        try:
            limit = int(normalized)
        except ValueError:
            fallback = f"{DEFAULT_RESULT_LIMIT:,}".replace(",", ".")
            self._notify(
                "warn",
                "Geçersiz satır sınırı",
                f"Satır sınırı sayı değil; {fallback} kayıt uygulanacak.",
            )
            return DEFAULT_RESULT_LIMIT
        return limit if limit > 0 else None

    def destroy(self) -> None:
        self._closed = True
        self._release_csv_routes()

    def build(self) -> None:
        raise NotImplementedError

    def _new_client_app(self) -> BaseApp:
        raise NotImplementedError

    def run(self, *, host: str = "127.0.0.1", port: int | None = None, show: bool = True) -> None:
        if host not in LOOPBACK_HOSTS and os.environ.get(ALLOW_REMOTE_ENV) != "1":
            raise RuntimeError(
                f"Uzak erişim için {ALLOW_REMOTE_ENV}=1 gerekli; "
                "uygulama kimlik doğrulaması içermez."
            )
        removed = cleanup_index(INDEX_DIR, ttl_days=index_ttl_days())
        if removed:
            logging.info(f"index temizliği: {len(removed)} dosya silindi")
        clients: WeakSet[BaseApp] = WeakSet()

        def shutdown() -> None:
            for client in tuple(clients):
                client.destroy()

        def root() -> None:
            client = self._new_client_app()
            clients.add(client)
            client.build()

        app.on_shutdown(shutdown)

        ui.run(
            root=root,
            host=host,
            port=port if port is not None else self.PORT,
            reload=False,
            show=show,
            title=self.TITLE,
            language="tr",
        )


class DataProphetApp(BaseApp):
    """NiceGUI arayüzü ve arka plan işlerinin kontrol birimi."""

    TITLE = "DataProphet v2.0 - Crystal"
    PORT = 8080

    def __init__(
        self,
        *,
        search_service: SearchService | None = None,
        family_service_factory: Callable[[], FamilyService] | None = None,
        io_runner: IoRunner | None = None,
        dialogs: Dialogs | None = None,
    ):
        super().__init__(io_runner=io_runner, dialogs=dialogs)
        self.search_service = search_service or SearchService()
        self.family_service_factory = family_service_factory or FamilyService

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
            self.result_link = ui.link("CSV'yi aç", target="#").classes("text-primary")
            self.result_link.set_visibility(False)

    def _build_search_tab(self) -> None:
        with ui.grid(columns=2).classes("w-full gap-4"):
            for label, field in SEARCH_FIELDS_MAP.items():
                entry = ui.input(label=f"{label}:").classes("w-full")
                entry.on("keydown.enter", self._on_search_click)
                self.search_entries[field] = entry

        with ui.row().classes("w-full items-end gap-4"):
            self.limit_entry = ui.input("Satır sınırı:", value=str(DEFAULT_RESULT_LIMIT))
            self.limit_entry.classes("w-48")
            self.limit_entry.on("keydown.enter", self._on_search_click)
            self.search_button = ui.button(
                "ARAMAYI BAŞLAT", on_click=self._on_search_click, icon="search"
            )

        ui.label(SEARCH_HINT).classes("text-caption text-grey-7")

    def _build_family_tab(self) -> None:
        with ui.column().classes("w-full items-center gap-4"):
            self.family_entry = ui.input("TC KİMLİK NUMARASI").classes("text-center text-h6 w-64")
            self.family_entry.on("keydown.enter", self._on_family_click)
            self.family_button = ui.button(
                "SOY AĞACINI ÇIKAR", on_click=self._on_family_click, icon="account_tree"
            )
        ui.label(FAMILY_HINT).classes("text-caption text-grey-7")

    async def _on_search_click(self) -> None:
        if not self._begin_confirm():
            return
        try:
            conds: dict[str, str] = {}
            for field, entry in self.search_entries.items():
                value = entry.value.strip()
                if value:
                    conds[field] = value
            if not conds:
                self._notify("warn", "Eksik kriter", "En az bir arama kriteri girin.")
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
            if not self._begin_job():
                return
            self._set_status("Arama yapılıyor...")
            self._active_jobs += 1
        finally:
            self._release_confirm()
        await self._run_search(conds, limit)

    async def _on_family_click(self) -> None:
        if self._confirming:
            return
        entry = self.family_entry
        tc = entry.value.strip() if entry is not None else ""
        if not is_valid_tc(tc):
            self._notify("warn", "Hata", "Geçersiz TC Numarası!")
            return
        if not self._begin_job():
            return
        self._set_status("Soy ağacı hazırlanıyor...")
        self._active_jobs += 1
        await self._run_family(tc)

    async def _run_search(self, conds: dict[str, str], limit: int | None = DEFAULT_RESULT_LIMIT):
        self._hide_csv_link()
        try:
            path, count, duration = await self._io_runner(
                self.search_service.search, conds, limit=limit
            )
            msg = f"{count} kayıt bulundu.\nSüre: {duration:.2f}s\nDosya: {_basename(path)}"
            if count >= 500_000:
                msg += "\n\nDikkat: büyük sonuç kümesi, görüntüleme yavaş olabilir."
            self._notify("info", "Tamamlandı", msg)
        except Exception as exc:
            logging.exception("Arama hatası")
            self._notify("error", "Hata", f"Arama hatası: {exc.__class__.__name__}")
        else:
            self._offer_csv(path)
        finally:
            self._finish_job()

    async def _run_family(self, tc: str) -> None:
        self._hide_csv_link()
        path = None
        try:
            result = await self._io_runner(self.family_service_factory().generate_tree, tc)
            self._notify("info", "Sonuç", _public_result(result))
            path = _saved_path(result)
        except Exception as exc:
            logging.exception("Soy ağacı hatası")
            self._notify("error", "Hata", f"Soy ağacı hatası: {exc.__class__.__name__}")
        else:
            if path is not None:
                self._offer_csv(path)
        finally:
            self._finish_job()

    def destroy(self) -> None:
        super().destroy()
        DatabaseProvider.closeall()

    def _new_client_app(self) -> DataProphetApp:
        """Her tarayıcı istemcisi için ayrı kontrolör üretir."""
        return DataProphetApp(
            search_service=self.search_service,
            family_service_factory=self.family_service_factory,
            io_runner=self._io_runner,
            dialogs=self._dialogs,
        )
