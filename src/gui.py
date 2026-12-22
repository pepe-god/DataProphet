from __future__ import annotations

import logging
import os
import re
import traceback
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Literal, Protocol
from weakref import WeakSet

from nicegui import app, run, ui
from nicegui.elements.button import Button
from nicegui.elements.input import Input
from nicegui.elements.label import Label

from .database import ConfigError, DatabaseProvider, get_ui_port
from .models import SEARCH_FIELDS_MAP, UNINDEXED_SEARCH_FIELDS
from .paths import ALLOW_REMOTE_ENV, INDEX_DIR, ensure_index_dir
from .services.base import QueryError
from .services.family import FamilyExportError, FamilyService
from .services.search import SearchService
from .utils import cleanup_index, is_valid_tc

if TYPE_CHECKING:
    from .old101.service import Old101Service

STATUS_READY = "Hazır"
DEFAULT_RESULT_LIMIT = 500_000
SEARCH_HINT = "İpucu: Kriter veya satır sınırı alanında Enter ile aramayı başlatın."
FAMILY_HINT = "İpucu: TC alanında Enter ile soy ağacını çıkarın."
DATA_SECTIONS = ("data109m", "data101m", "GSMDATA", "ADRESSDATA")

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
_LIMIT_STRIP_TRANS = str.maketrans("", "", " \u00a0\u202f")
_LIMIT_RE = re.compile(r"[+-]?(?:\d{1,3}(?:\.\d{3})+|\d+)")
_DEFAULT_LIMIT_LABEL = f"{DEFAULT_RESULT_LIMIT:,}".replace(",", ".")
_UNINDEXED_LABELS = ", ".join(
    label for label, field in SEARCH_FIELDS_MAP.items() if field in UNINDEXED_SEARCH_FIELDS
)


def _saved_path(message: str) -> str | None:
    """Kaydedildi mesajından dosya yolunu çıkarır; yoksa None döner."""
    prefix = "Kaydedildi: "
    return message[len(prefix) :] if message.startswith(prefix) else None


def _config_availability() -> dict[str, bool]:
    """Ana ve opsiyonel veri bölümlerinin config'de kullanılabilir olup olmadığını döner."""
    try:
        return {name: DatabaseProvider.has_database(name) for name in DATA_SECTIONS}
    except ConfigError:
        return dict.fromkeys(DATA_SECTIONS, False)


def _friendly_error(exc: Exception, action: str) -> str:
    """Kullanıcıya sınıf adı yerine anlaşılır hata metni gösterir."""
    if isinstance(exc, ConfigError):
        return f"{action}: yapılandırma hatası; config.ini bölümlerini kontrol edin."
    if isinstance(exc, QueryError):
        return f"{action}: veritabanına ulaşılamadı; bağlantı bilgilerini kontrol edin."
    return f"{action}: {exc.__class__.__name__}"


def log_family_error(message: str, exc: Exception) -> None:
    """Soy ağacı hatasını PII sızdırmadan loglar; QueryError ayrıntısı korunur."""
    if isinstance(exc, QueryError):
        logging.exception(message)
        return
    detail = type(exc).__name__
    if isinstance(exc, FamilyExportError):
        detail = f"{detail} ({exc.cause_type})"
    frames = "".join(traceback.format_tb(exc.__traceback__)).rstrip()
    logging.error("%s\n%s", message, f"{detail}\n{frames}" if frames else detail)


def public_result(message: str) -> str:
    """Kaydedildi mesajındaki mutlak yolu `index/<dosya>` olarak gösterir."""
    path = _saved_path(message)
    return f"Kaydedildi: index/{os.path.basename(path)}" if path is not None else message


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
    PORT_KEY = "web_port"
    # Alt sınıf başına değişen uyarı metinleri.
    SEARCH_EMPTY_TITLE = "Eksik kriter"
    SEARCH_EMPTY_MESSAGE = "En az bir arama kriteri girin."
    FAMILY_INVALID_TITLE = "Hata"
    FAMILY_INVALID_MESSAGE = "Geçersiz TC Numarası!"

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
        self._active_jobs = max(0, self._active_jobs - 1)
        finished = self._active_jobs == 0
        if finished and not self._closed:
            self._set_idle()
        return finished

    def _requested_limit(self) -> int | None:
        """Alan yoksa veya sınırsız seçildiyse None döner."""
        entry = self.limit_entry
        raw = entry.value.strip() if entry is not None else ""
        if not raw or raw.lower() in {"sınırsız", "sinirsiz", "unlimited"}:
            return None
        normalized = raw.translate(_LIMIT_STRIP_TRANS)
        # Binlik ayraçlı biçimde noktaları at; eşleşmezse int() hata verip uyarıya düşer.
        if _LIMIT_RE.fullmatch(normalized):
            normalized = normalized.replace(".", "")
        try:
            limit = int(normalized)
        except ValueError:
            self._notify(
                "warn",
                "Geçersiz satır sınırı",
                f"Satır sınırı sayı değil; {_DEFAULT_LIMIT_LABEL} kayıt uygulanacak.",
            )
            return DEFAULT_RESULT_LIMIT
        if limit <= 0:
            self._notify(
                "warn",
                "Geçersiz satır sınırı",
                f"Satır sınırı pozitif olmalı; {_DEFAULT_LIMIT_LABEL} kayıt uygulanacak.",
            )
            return DEFAULT_RESULT_LIMIT
        return limit

    def _collect_criteria(self) -> dict[str, str]:
        raise NotImplementedError

    async def _search_limit_and_confirm(self, criteria: dict[str, str]) -> tuple[bool, int | None]:
        raise NotImplementedError

    async def _run_search(self, criteria: dict[str, str], limit: int | None) -> None:
        raise NotImplementedError

    async def _run_family(self, tc: str) -> None:
        raise NotImplementedError

    async def _on_search_click(self) -> None:
        if not self._begin_confirm():
            return
        try:
            criteria = self._collect_criteria()
            if not criteria:
                self._notify("warn", self.SEARCH_EMPTY_TITLE, self.SEARCH_EMPTY_MESSAGE)
                return
            ok, limit = await self._search_limit_and_confirm(criteria)
            if not ok:
                return
            if not self._begin_job():
                return
            self._set_status("Arama yapılıyor...")
            self._active_jobs += 1
        finally:
            self._release_confirm()
        await self._run_search(criteria, limit)

    async def _on_family_click(self) -> None:
        if self._confirming:
            return
        entry = self.family_entry
        tc = entry.value.strip() if entry is not None else ""
        if not is_valid_tc(tc):
            self._notify("warn", self.FAMILY_INVALID_TITLE, self.FAMILY_INVALID_MESSAGE)
            return
        if not self._begin_job():
            return
        self._set_status("Soy ağacı hazırlanıyor...")
        self._active_jobs += 1
        await self._run_family(tc)

    def destroy(self) -> None:
        self._closed = True

    def build(self) -> None:
        raise NotImplementedError

    def _new_client_app(self) -> BaseApp:
        raise NotImplementedError

    def run(self, *, host: str = "127.0.0.1", port: int | None = None, show: bool = True) -> None:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
        if host not in LOOPBACK_HOSTS and os.environ.get(ALLOW_REMOTE_ENV) != "1":
            raise RuntimeError(
                f"Uzak erişim için {ALLOW_REMOTE_ENV}=1 gerekli; "
                "uygulama kimlik doğrulaması içermez."
            )
        if port is None:
            port = get_ui_port(self.PORT_KEY, self.PORT)
        ensure_index_dir()
        removed = cleanup_index(INDEX_DIR)
        if removed:
            logging.info(f"index temizliği: {len(removed)} dosya silindi")
        clients: WeakSet[BaseApp] = WeakSet()

        def shutdown() -> None:
            for client in tuple(clients):
                client.destroy()
            DatabaseProvider.closeall()

        def root() -> None:
            client = self._new_client_app()
            clients.add(client)
            client.build()

        app.on_shutdown(shutdown)

        ui.run(
            root=root,
            host=host,
            port=port,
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
        old101_service: Old101Service | None = None,
        availability: dict[str, bool] | None = None,
        io_runner: IoRunner | None = None,
        dialogs: Dialogs | None = None,
    ):
        super().__init__(io_runner=io_runner, dialogs=dialogs)
        self.search_service = search_service or SearchService()
        self.family_service_factory = family_service_factory or FamilyService
        self.availability = (
            dict(availability) if availability is not None else _config_availability()
        )
        self.data109m_enabled = self.availability.get("data109m", False)
        self.old101_enabled = self.availability.get("data101m", False)
        self.gsm_enabled = self.availability.get("GSMDATA", False)
        self.address_enabled = self.availability.get("ADRESSDATA", False)
        self.old101_service = old101_service
        if self.old101_enabled and self.old101_service is None:
            from .old101.service import Old101Service

            self.old101_service = Old101Service()
        self.old101_app: BaseApp | None = None
        self.dark_mode = None

    def build(self) -> None:
        """NiceGUI istemcisi için sayfayı kurar."""
        with ui.column().classes("w-full max-w-4xl mx-auto p-6 gap-4"):
            ui.label("DATAPROPHET").classes("text-3xl font-bold text-green-7")
            self._build_availability_notice()

            if self.data109m_enabled or self.old101_enabled:
                with ui.tabs() as tabs:
                    search_tab = (
                        ui.tab("Gelişmiş Arama", icon="search") if self.data109m_enabled else None
                    )
                    family_tab = (
                        ui.tab("Soy Ağacı Sorgula", icon="account_tree")
                        if self.data109m_enabled
                        else None
                    )
                    old101_tab = ui.tab("101 Veri", icon="storage") if self.old101_enabled else None

                default_tab = search_tab or old101_tab
                with ui.tab_panels(tabs, value=default_tab).classes("w-full"):
                    if search_tab is not None:
                        with ui.tab_panel(search_tab):
                            self._build_search_tab()
                    if family_tab is not None:
                        with ui.tab_panel(family_tab):
                            self._build_family_tab()
                    if old101_tab is not None:
                        with ui.tab_panel(old101_tab):
                            self._build_old101_panel()

            self.status_label = ui.label(STATUS_READY).classes("text-caption")
            self._build_dark_mode()

    def _availability_notes(self) -> list[str]:
        notes = []
        if not self.data109m_enabled:
            notes.append("109m bölümü tanımlı değil")
        if not self.old101_enabled:
            notes.append("101m bölümü tanımlı değil")
        if self.data109m_enabled:
            missing = []
            if not self.gsm_enabled:
                missing.append("GSM")
            if not self.address_enabled:
                missing.append("adres")
            if missing:
                notes.append(f"{'/'.join(missing)} verisi yok (opsiyonel)")
        elif self.old101_enabled and not self.gsm_enabled:
            notes.append("GSM verisi yok (opsiyonel)")
        if not notes:
            return []
        if not self.data109m_enabled and not self.old101_enabled:
            notes.append("config.ini içinde veri bölümü yok")
        return notes

    def _build_availability_notice(self) -> None:
        notes = self._availability_notes()
        if notes:
            ui.label("Veri durumu: " + " • ".join(notes)).classes("text-caption text-orange-8")

    def _build_dark_mode(self) -> None:
        self.dark_mode = ui.dark_mode(value=False)
        with ui.page_sticky(position="bottom-right", x_offset=18, y_offset=18):
            ui.button(icon="dark_mode", on_click=self.dark_mode.toggle).props(
                'round unelevated color=primary aria-label="Koyu tema"'
            ).tooltip("Koyu tema")

    def _build_old101_panel(self) -> None:
        from .old101.ui import Old101App

        self.old101_app = Old101App(
            service=self.old101_service,
            io_runner=self._io_runner,
            dialogs=self._dialogs,
        )
        self.old101_app.build()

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

        ui.label(SEARCH_HINT).classes("text-caption")

    def _build_family_tab(self) -> None:
        with ui.column().classes("w-full items-center gap-4"):
            self.family_entry = ui.input("TC KİMLİK NUMARASI").classes("text-center text-h6 w-64")
            self.family_entry.on("keydown.enter", self._on_family_click)
            self.family_button = ui.button(
                "SOY AĞACINI ÇIKAR", on_click=self._on_family_click, icon="account_tree"
            )
        ui.label(FAMILY_HINT).classes("text-caption")
        if not (self.gsm_enabled and self.address_enabled):
            ui.label("GSM/adres verisi tanımlı değil; bu alanlar boş bırakılır.").classes(
                "text-caption text-orange-8"
            )

    def _collect_criteria(self) -> dict[str, str]:
        return {
            field: value
            for field, entry in self.search_entries.items()
            if (value := entry.value.strip())
        }

    async def _search_limit_and_confirm(self, criteria: dict[str, str]) -> tuple[bool, int | None]:
        wide = any("%" in value for value in criteria.values()) or any(
            field in UNINDEXED_SEARCH_FIELDS for field in criteria
        )
        if wide and not await self._dialogs.confirm(
            "Geniş Tarama",
            "Kriterlerden biri '%' içeriyor veya indekssiz bir alan "
            f"({_UNINDEXED_LABELS}) kullanıyor; bu tüm tabloyu "
            "tarayabilir (108M satır).\nDevam edilsin mi?",
        ):
            return False, None
        limit = self._requested_limit()
        if limit is None and not await self._dialogs.confirm(
            "Sınırsız Arama",
            "Satır sınırı yok; 100M+ kayıt ve yüzlerce MB CSV üretilebilir.\nDevam edilsin mi?",
        ):
            return False, None
        return True, limit

    async def _run_search(self, criteria: dict[str, str], limit: int | None = DEFAULT_RESULT_LIMIT):
        try:
            path, count, duration = await self._io_runner(
                self.search_service.search, criteria, limit=limit
            )
            msg = (
                f"{count} kayıt bulundu.\nSüre: {duration:.2f}s\n"
                f"Dosya: index/{os.path.basename(path)}"
            )
            if count >= 500_000:
                msg += "\n\nDikkat: büyük sonuç kümesi, görüntüleme yavaş olabilir."
            self._notify("info", "Tamamlandı", msg)
        except Exception as exc:
            logging.exception("Arama hatası")
            self._notify("error", "Hata", _friendly_error(exc, "Arama"))
        finally:
            self._finish_job()

    async def _run_family(self, tc: str) -> None:
        try:
            result = await self._io_runner(self.family_service_factory().generate_tree, tc)
            self._notify("info", "Sonuç", public_result(result))
        except Exception as exc:
            log_family_error("Soy ağacı hatası", exc)
            self._notify("error", "Hata", _friendly_error(exc, "Soy ağacı"))
        finally:
            self._finish_job()

    def destroy(self) -> None:
        super().destroy()
        if self.old101_app is not None:
            self.old101_app.destroy()

    def _new_client_app(self) -> DataProphetApp:
        """Her tarayıcı istemcisi için ayrı kontrolör üretir."""
        return DataProphetApp(
            search_service=self.search_service,
            family_service_factory=self.family_service_factory,
            old101_service=self.old101_service,
            availability=self.availability,
            io_runner=self._io_runner,
            dialogs=self._dialogs,
        )
