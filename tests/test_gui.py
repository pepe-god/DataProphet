import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from nicegui.client import Client
from nicegui.elements.button import Button
from nicegui.elements.label import Label
from nicegui.elements.page_sticky import PageSticky
from nicegui.page import page

from src.database import ConfigError, DatabaseProvider
from src.gui import (
    DATA_SECTIONS,
    DEFAULT_RESULT_LIMIT,
    FAMILY_HINT,
    SEARCH_HINT,
    STATUS_READY,
    BrowserDialogs,
    DataProphetApp,
    _config_availability,
    _friendly_error,
)
from src.models import SEARCH_FIELDS_MAP
from src.old101.service import SEARCH_FIELDS as DATA101M_SEARCH_FIELDS
from src.paths import INDEX_DIR
from src.services.base import QueryError
from src.services.family import FamilyExportError

VALID_TC = "12345678901"


class FakeDialogs:
    def __init__(self, *answers: bool):
        self.answers = list(answers)
        self.confirmations: list[tuple[str, str]] = []
        self.messages: list[tuple[str, str, str]] = []

    async def confirm(self, title: str, message: str) -> bool:
        self.confirmations.append((title, message))
        return self.answers.pop(0) if self.answers else True

    def info(self, title: str, message: str) -> None:
        self.messages.append(("info", title, message))

    def warn(self, title: str, message: str) -> None:
        self.messages.append(("warn", title, message))

    def error(self, title: str, message: str) -> None:
        self.messages.append(("error", title, message))


class BlockingDialogs(FakeDialogs):
    """Confirm bekleyen ikinci tıklamayı kilitleme yarışını test eder."""

    def __init__(self):
        super().__init__()
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def confirm(self, title, message):
        self.started.set()
        await self.release.wait()
        return True


async def inline_io(callback, *args, **kwargs):
    return callback(*args, **kwargs)


async def press_enter(element):
    listeners = [
        listener
        for listener in element._event_listeners.values()
        if listener.type == "keydown.enter"
    ]
    if len(listeners) != 1:
        raise AssertionError(f"expected one keydown.enter listener, got {len(listeners)}")
    result = listeners[0].handler()
    if asyncio.iscoroutine(result):
        await result


class GatedIo:
    """Her çağrıyı ayrı olayla bekletip serbest bırakan io koşucusu."""

    def __init__(self):
        self.gates: list[tuple[asyncio.Event, asyncio.Event]] = []
        self.calls = 0

    def add_gate(self) -> tuple[asyncio.Event, asyncio.Event]:
        gate = (asyncio.Event(), asyncio.Event())
        self.gates.append(gate)
        return gate

    async def __call__(self, callback, *args, **kwargs):
        entered, release = self.gates[self.calls]
        self.calls += 1
        entered.set()
        await release.wait()
        return callback(*args, **kwargs)


class GuiTestCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        availability = {
            "data109m": True,
            "data101m": False,
            "GSMDATA": True,
            "ADRESSDATA": True,
        }
        patcher = patch("src.gui._config_availability", return_value=availability)
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_app(
        self,
        *,
        answers=(),
        search=None,
        family=None,
        io_runner=inline_io,
        data109m=True,
        old101=False,
        gsm=True,
        address=True,
        old101_service=None,
    ):
        self.dialogs = FakeDialogs(*answers)
        self.search_service = search or Mock(search=Mock(return_value=("/tmp/out.csv", 3, 1.5)))
        self.family_service = family or Mock(
            generate_tree=Mock(return_value="Kaydedildi: /tmp/a.csv")
        )
        old101_service = old101_service or Mock(
            search=Mock(return_value=("/tmp/o.csv", 3, 1.5)),
            family_tree=Mock(return_value=("Kaydedildi: /tmp/o.csv", 2)),
        )
        self.old101_service = old101_service
        app = DataProphetApp(
            search_service=self.search_service,
            family_service_factory=lambda: self.family_service,
            old101_service=old101_service,
            availability={
                "data109m": data109m,
                "data101m": old101,
                "GSMDATA": gsm,
                "ADRESSDATA": address,
            },
            io_runner=io_runner,
            dialogs=self.dialogs,
        )
        with Client(page("/")):
            app.build()
        return app

    def make_gated_app(self, io):
        return self.make_app(io_runner=io)


class TestGuiBuild(GuiTestCase):
    async def test_constants_and_layout(self):
        app = self.make_app()
        self.assertEqual(set(app.search_entries), set(SEARCH_FIELDS_MAP.values()))
        self.assertEqual(app.limit_entry.value, str(DEFAULT_RESULT_LIMIT))
        self.assertEqual(app._requested_limit(), DEFAULT_RESULT_LIMIT)
        self.assertEqual(self.dialogs.messages, [])
        self.assertIsNotNone(app.family_entry)
        self.assertIsNotNone(app.search_button)
        self.assertIsNotNone(app.family_button)
        app._set_busy()
        app._set_status("İŞLEM SÜRÜYOR")
        self.assertFalse(app.search_button.enabled)
        self.assertFalse(app.family_button.enabled)
        app._set_idle()
        self.assertEqual(app.status_label.text, STATUS_READY)
        self.assertTrue(app.search_button.enabled)
        self.assertTrue(app.family_button.enabled)

    async def test_requested_limit_table(self):
        app = self.make_app()
        warn = (
            "warn",
            "Geçersiz satır sınırı",
            "Satır sınırı sayı değil; 500.000 kayıt uygulanacak.",
        )
        positive_warn = (
            "warn",
            "Geçersiz satır sınırı",
            "Satır sınırı pozitif olmalı; 500.000 kayıt uygulanacak.",
        )
        for raw, expected, warning in (
            ("500000", 500_000, None),
            ("1000", 1_000, None),
            ("1.000", 1_000, None),
            ("1.000.000", 1_000_000, None),
            ("500 000", 500_000, None),
            ("500\u00a0000", 500_000, None),
            ("500\u202f000", 500_000, None),
            ("+500", 500, None),
            ("-5", DEFAULT_RESULT_LIMIT, positive_warn),
            ("0", DEFAULT_RESULT_LIMIT, positive_warn),
            ("", None, None),
            ("sınırsız", None, None),
            ("SINIRSIZ", None, None),
            ("unlimited", None, None),
            ("abc", DEFAULT_RESULT_LIMIT, warn),
            ("1.2", DEFAULT_RESULT_LIMIT, warn),
            ("1.5", DEFAULT_RESULT_LIMIT, warn),
        ):
            with self.subTest(raw=raw):
                before = len(self.dialogs.messages)
                app.limit_entry.value = raw
                self.assertEqual(app._requested_limit(), expected)
                self.assertEqual(self.dialogs.messages[before:], [warning] if warning else [])

    async def test_keyboard_hints_rendered(self):
        app = self.make_app()
        labels = [
            element.text
            for element in app.search_button.client.elements.values()
            if isinstance(element, Label)
        ]
        self.assertIn(SEARCH_HINT, labels)
        self.assertIn(FAMILY_HINT, labels)


class TestAvailabilityUi(GuiTestCase):
    def _labels(self, app):
        return [
            element.text
            for element in app.dark_mode.client.elements.values()
            if isinstance(element, Label)
        ]

    async def test_only_101m_builds_101_panel_without_main_tabs(self):
        app = self.make_app(data109m=False, old101=True, gsm=False, address=False)
        self.assertEqual(app.search_entries, {})
        self.assertIsNone(app.family_entry)
        self.assertIsNone(app.limit_entry)
        self.assertIsNotNone(app.old101_app)
        labels = self._labels(app)
        self.assertTrue(any("109m bölümü tanımlı değil" in text for text in labels))
        self.assertTrue(any("GSM verisi yok" in text for text in labels))

    async def test_availability_notes_are_pure_and_descriptive(self):
        app = self.make_app(data109m=False, old101=True, gsm=False, address=False)
        self.assertEqual(
            app._availability_notes(), ["109m bölümü tanımlı değil", "GSM verisi yok (opsiyonel)"]
        )

    async def test_no_data_notes_include_configuration_hint(self):
        app = self.make_app(data109m=False, old101=False, gsm=False, address=False)
        self.assertEqual(
            app._availability_notes(),
            [
                "109m bölümü tanımlı değil",
                "101m bölümü tanımlı değil",
                "config.ini içinde veri bölümü yok",
            ],
        )

    async def test_only101_with_gsm_has_no_optional_warning(self):
        app = self.make_app(data109m=False, old101=True, gsm=True, address=False)
        self.assertEqual(app._availability_notes(), ["109m bölümü tanımlı değil"])

    async def test_full_availability_has_no_status_warning(self):
        app = self.make_app(old101=True)
        self.assertFalse(any("Veri durumu:" in text for text in self._labels(app)))

    async def test_only_109m_hides_101_and_keeps_main_tabs(self):
        app = self.make_app()
        self.assertIsNone(app.old101_app)
        self.assertTrue(app.search_entries)
        self.assertIsNotNone(app.family_entry)
        labels = self._labels(app)
        self.assertTrue(any("101m bölümü tanımlı değil" in text for text in labels))

    async def test_no_main_sections_shows_configuration_notice(self):
        app = self.make_app(data109m=False, old101=False)
        self.assertEqual(app.search_entries, {})
        self.assertIsNone(app.old101_app)
        labels = self._labels(app)
        self.assertTrue(any("config.ini içinde veri bölümü yok" in text for text in labels))

    async def test_optional_gsm_address_note_in_family_tab(self):
        app = self.make_app(gsm=False, address=False)
        labels = self._labels(app)
        self.assertIn("GSM/adres verisi tanımlı değil; bu alanlar boş bırakılır.", labels)

    async def test_dark_mode_toggle_is_bottom_right(self):
        app = self.make_app()
        self.assertIsNotNone(app.dark_mode)
        self.assertFalse(app.dark_mode.value)
        app.dark_mode.toggle()
        self.assertTrue(app.dark_mode.value)
        stickies = [
            element
            for element in app.dark_mode.client.elements.values()
            if isinstance(element, PageSticky)
        ]
        self.assertTrue(
            any(element._props.get("position") == "bottom-right" for element in stickies)
        )
        buttons = [
            element
            for element in app.dark_mode.client.elements.values()
            if isinstance(element, Button)
        ]
        self.assertTrue(
            any("Koyu tema" in element._props.get("aria-label", "") for element in buttons)
        )


class TestOld101Merge(GuiTestCase):
    async def test_tab_is_hidden_without_old101_config(self):
        app = self.make_app()
        self.assertFalse(app.old101_enabled)
        self.assertIsNone(app.old101_app)

    async def test_tab_builds_with_shared_service(self):
        service = Mock(
            search=Mock(return_value=("/tmp/o.csv", 3, 1.5)),
            family_tree=Mock(return_value=("Kaydedildi: /tmp/o.csv", 2)),
        )
        app = self.make_app(old101=True, old101_service=service)
        self.assertTrue(app.old101_enabled)
        self.assertIsNotNone(app.old101_app)
        self.assertIs(app.old101_app.service, service)
        self.assertEqual(set(app.old101_app.search_entries), set(DATA101M_SEARCH_FIELDS))
        self.assertEqual(set(app.search_entries), set(SEARCH_FIELDS_MAP.values()))

    async def test_enabled_without_injected_service_creates_default(self):
        with patch("src.old101.service.Old101Service") as service_cls:
            app = DataProphetApp(
                availability={
                    "data109m": True,
                    "data101m": True,
                    "GSMDATA": True,
                    "ADRESSDATA": True,
                }
            )
        service_cls.assert_called_once_with()
        self.assertIs(app.old101_service, service_cls.return_value)

    async def test_embedded_panel_actions_use_101_service(self):
        service = Mock(
            search=Mock(return_value=("/tmp/o.csv", 3, 1.5)),
            family_tree=Mock(return_value=("Kaydedildi: /tmp/o.csv", 2)),
        )
        app = self.make_app(old101=True, old101_service=service)
        panel = app.old101_app
        panel.search_entries["Adı"].value = "Ali"
        await panel._on_search_click()
        panel.family_entry.value = VALID_TC
        await panel._on_family_click()
        service.search.assert_called_once_with({"Adı": "Ali"}, limit=DEFAULT_RESULT_LIMIT)
        service.family_tree.assert_called_once_with(VALID_TC)
        self.assertEqual([message[0] for message in self.dialogs.messages], ["info", "info"])

    async def test_new_client_reuses_panel_service_and_flag(self):
        app = self.make_app(old101=True)
        client = app._new_client_app()
        self.assertIs(client.old101_service, app.old101_service)
        self.assertTrue(client.old101_enabled)
        self.assertEqual(client.availability, app.availability)

    async def test_destroy_closes_embedded_panel(self):
        app = self.make_app(old101=True)
        app.destroy()
        self.assertTrue(app._closed)
        self.assertTrue(app.old101_app._closed)


class TestAvailabilityFromConfig(unittest.TestCase):
    def test_only_one_main_section_is_enabled(self):
        cases = (
            ("[data101m]\ndatabase = 101m\n", "data101m"),
            ("[data109m]\ndatabase = 109m\n", "data109m"),
        )
        for body, enabled in cases:
            with self.subTest(enabled=enabled), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "config.ini"
                path.write_text(body, encoding="utf-8")
                with patch.dict(os.environ, {"DATAPROPHET_CONFIG": str(path)}):
                    DatabaseProvider.closeall()
                    self.addCleanup(DatabaseProvider.closeall)
                    availability = _config_availability()
                self.assertEqual(
                    availability,
                    {
                        "data109m": enabled == "data109m",
                        "data101m": enabled == "data101m",
                        "GSMDATA": False,
                        "ADRESSDATA": False,
                    },
                )


class TestDefaultAvailability(unittest.IsolatedAsyncioTestCase):
    async def test_constructor_uses_config_probe(self):
        availability = {
            "data109m": True,
            "data101m": False,
            "GSMDATA": True,
            "ADRESSDATA": True,
        }
        with patch("src.gui._config_availability", return_value=availability) as probe:
            app = DataProphetApp(
                availability=None,
                io_runner=inline_io,
                dialogs=FakeDialogs(),
            )
        probe.assert_called_once_with()
        self.assertTrue(app.data109m_enabled)
        self.assertFalse(app.old101_enabled)


class TestFriendlyErrors(unittest.TestCase):
    def test_config_error(self):
        message = _friendly_error(ConfigError("x"), "Arama")
        self.assertEqual(
            message, "Arama: yapılandırma hatası; config.ini bölümlerini kontrol edin."
        )

    def test_query_error(self):
        message = _friendly_error(QueryError("x"), "Soy ağacı")
        self.assertEqual(
            message,
            "Soy ağacı: veritabanına ulaşılamadı; bağlantı bilgilerini kontrol edin.",
        )

    def test_unknown_error_keeps_class_name(self):
        self.assertEqual(_friendly_error(RuntimeError("x"), "Arama"), "Arama: RuntimeError")


class TestDataAvailability(unittest.TestCase):
    def test_config_availability(self):
        expected = {
            "data109m": True,
            "data101m": False,
            "GSMDATA": True,
            "ADRESSDATA": False,
        }
        with patch("src.gui.DatabaseProvider.has_database", side_effect=expected.get) as has_db:
            self.assertEqual(_config_availability(), expected)
        self.assertEqual(
            [call.args[0] for call in has_db.call_args_list],
            list(DATA_SECTIONS),
        )

    def test_config_error_means_no_data(self):
        with patch("src.gui.DatabaseProvider.has_database", side_effect=ConfigError("yok")):
            self.assertEqual(_config_availability(), dict.fromkeys(DATA_SECTIONS, False))


class TestSearchClick(GuiTestCase):
    async def test_empty_values_do_not_submit(self):
        app = self.make_app()
        await app._on_search_click()
        self.assertEqual(self.dialogs.confirmations, [])
        self.search_service.search.assert_not_called()
        self.assertFalse(app._busy)

    async def test_empty_search_warns_without_submit(self):
        app = self.make_app()
        await app._on_search_click()
        self.assertEqual(
            self.dialogs.messages,
            [("warn", "Eksik kriter", "En az bir arama kriteri girin.")],
        )
        self.assertEqual(self.dialogs.confirmations, [])
        self.search_service.search.assert_not_called()
        self.assertFalse(app._busy)
        self.assertEqual(app._active_jobs, 0)
        self.assertFalse(app._confirming)

    async def test_invalid_limit_warns_once_and_uses_default(self):
        app = self.make_app()
        app.limit_entry.value = "abc"
        app.search_entries["AD"].value = "A"
        await app._on_search_click()
        self.search_service.search.assert_called_once_with({"AD": "A"}, limit=DEFAULT_RESULT_LIMIT)
        warnings = [message for message in self.dialogs.messages if message[0] == "warn"]
        self.assertEqual(len(warnings), 1)
        self.assertEqual(warnings[0][1], "Geçersiz satır sınırı")
        self.assertIn("500.000", warnings[0][2])
        self.assertEqual(self.dialogs.confirmations, [])

    async def test_wildcard_needs_confirmation(self):
        app = self.make_app(answers=[False])
        app.search_entries["AD"].value = "A%i"
        await app._on_search_click()
        self.assertEqual(self.dialogs.confirmations[0][0], "Geniş Tarama")
        self.assertIn("%", self.dialogs.confirmations[0][1])
        self.search_service.search.assert_not_called()
        self.assertFalse(app._busy)

    async def test_accepted_wildcard_submits_trimmed_conditions(self):
        app = self.make_app(answers=[True])
        app.search_entries["AD"].value = "  A%i  "
        app.search_entries["SOYAD"].value = "   "
        await app._on_search_click()
        self.search_service.search.assert_called_once_with(
            {"AD": "A%i"}, limit=DEFAULT_RESULT_LIMIT
        )
        self.assertEqual(len(self.dialogs.confirmations), 1)
        self.assertFalse(app._busy)
        self.assertEqual(app.status_label.text, STATUS_READY)

    async def test_unindexed_field_needs_confirmation(self):
        app = self.make_app(answers=[False])
        app.search_entries["GSM"].value = "5551112233"
        await app._on_search_click()
        self.assertEqual(self.dialogs.confirmations[0][0], "Geniş Tarama")
        message = self.dialogs.confirmations[0][1]
        self.assertIn("indekssiz", message)
        for label in ("GSM", "Doğum Yeri", "Memleket Köyü"):
            self.assertIn(label, message)
        self.search_service.search.assert_not_called()

    async def test_unlimited_needs_confirmation(self):
        app = self.make_app(answers=[False])
        app.limit_entry.value = "sınırsız"
        app.search_entries["AD"].value = "A"
        await app._on_search_click()
        self.assertEqual(self.dialogs.confirmations[0][0], "Sınırsız Arama")
        self.search_service.search.assert_not_called()

        accepted = self.make_app(answers=[True])
        accepted.limit_entry.value = "unlimited"
        accepted.search_entries["AD"].value = "A"
        await accepted._on_search_click()
        self.search_service.search.assert_called_with({"AD": "A"}, limit=None)

    async def test_confirmation_latch_blocks_second_click(self):
        dialogs = BlockingDialogs()
        service = Mock(search=Mock(return_value=("/tmp/out.csv", 1, 0.5)))
        app = DataProphetApp(
            search_service=service,
            family_service_factory=lambda: Mock(),
            io_runner=inline_io,
            dialogs=dialogs,
        )
        with Client(page("/")):
            app.build()
        app.search_entries["AD"].value = "A%i"
        first = asyncio.create_task(app._on_search_click())
        await dialogs.started.wait()
        second = asyncio.create_task(app._on_search_click())
        await asyncio.sleep(0)
        self.assertTrue(app._confirming)
        dialogs.release.set()
        await asyncio.gather(first, second)
        service.search.assert_called_once()

    async def test_search_inputs_wire_enter_to_guarded_click(self):
        app = self.make_app()
        for entry in (*app.search_entries.values(), app.limit_entry):
            listeners = [
                listener
                for listener in entry._event_listeners.values()
                if listener.type == "keydown.enter"
            ]
            self.assertEqual(len(listeners), 1)
            self.assertEqual(listeners[0].handler, app._on_search_click)

        app.search_entries["AD"].value = "A"
        await press_enter(app.search_entries["AD"])
        self.search_service.search.assert_called_once_with({"AD": "A"}, limit=DEFAULT_RESULT_LIMIT)
        app._busy = True
        await press_enter(app.limit_entry)
        self.search_service.search.assert_called_once()

    async def test_enter_uses_confirmation_latch(self):
        dialogs = BlockingDialogs()
        service = Mock(search=Mock(return_value=("/tmp/out.csv", 1, 0.5)))
        app = DataProphetApp(
            search_service=service,
            family_service_factory=lambda: Mock(),
            io_runner=inline_io,
            dialogs=dialogs,
        )
        with Client(page("/")):
            app.build()
        app.search_entries["AD"].value = "A%i"
        first = asyncio.create_task(press_enter(app.search_entries["AD"]))
        await dialogs.started.wait()
        second = asyncio.create_task(press_enter(app.limit_entry))
        await asyncio.sleep(0)
        self.assertTrue(app._confirming)
        dialogs.release.set()
        await asyncio.gather(first, second)
        service.search.assert_called_once()

    async def test_enter_dispatches_through_nicegui_pipeline(self):
        app = self.make_app()
        entry = app.search_entries["AD"]
        entry.value = "A"
        listener_id = next(
            key
            for key, listener in entry._event_listeners.items()
            if listener.type == "keydown.enter"
        )
        with patch("nicegui.core.loop", asyncio.get_running_loop()):
            entry._handle_event({"listener_id": listener_id, "args": {}})
        for _ in range(10):
            if self.search_service.search.called:
                break
            await asyncio.sleep(0)
        self.search_service.search.assert_called_once_with({"AD": "A"}, limit=DEFAULT_RESULT_LIMIT)


class TestFamilyClick(GuiTestCase):
    async def test_invalid_tc_warns_and_does_not_submit(self):
        app = self.make_app()
        app.family_entry.value = "123"
        await app._on_family_click()
        self.assertEqual(self.dialogs.messages[-1], ("warn", "Hata", "Geçersiz TC Numarası!"))
        self.family_service.generate_tree.assert_not_called()
        self.assertFalse(app._busy)

    async def test_valid_tc_submits_and_reports_file(self):
        app = self.make_app()
        app.family_entry.value = f" {VALID_TC} "
        await app._on_family_click()
        self.family_service.generate_tree.assert_called_once_with(VALID_TC)
        self.assertEqual(self.dialogs.messages[-1], ("info", "Sonuç", "Kaydedildi: index/a.csv"))
        self.assertFalse(app._busy)

    async def test_family_enter_wires_guarded_click(self):
        app = self.make_app()
        listeners = [
            listener
            for listener in app.family_entry._event_listeners.values()
            if listener.type == "keydown.enter"
        ]
        self.assertEqual(len(listeners), 1)
        self.assertEqual(listeners[0].handler, app._on_family_click)
        app.family_entry.value = f" {VALID_TC} "
        await press_enter(app.family_entry)
        self.family_service.generate_tree.assert_called_once_with(VALID_TC)
        app._busy = True
        await press_enter(app.family_entry)
        self.family_service.generate_tree.assert_called_once()


class TestRunSearch(GuiTestCase):
    async def test_success_reports_count_duration_and_path(self):
        app = self.make_app()
        app._active_jobs = 1
        await app._run_search({"AD": "A"}, 10)
        self.search_service.search.assert_called_once_with({"AD": "A"}, limit=10)
        level, title, msg = self.dialogs.messages[-1]
        self.assertEqual((level, title), ("info", "Tamamlandı"))
        self.assertIn("3 kayıt bulundu.", msg)
        self.assertIn("Süre: 1.50s", msg)
        self.assertIn("Dosya: index/out.csv", msg)
        self.assertNotIn("/tmp", msg)
        self.assertNotIn("Dikkat", msg)
        self.assertEqual(app.status_label.text, STATUS_READY)
        self.assertTrue(app.search_button.enabled)

    async def test_large_result_adds_warning(self):
        self.search = Mock(search=Mock(return_value=("/tmp/o.csv", 500_000, 2.0)))
        app = self.make_app(search=self.search)
        app._active_jobs = 1
        await app._run_search({"AD": "A"})
        self.assertIn("Dikkat: büyük sonuç kümesi", self.dialogs.messages[-1][2])

    async def test_query_error_hides_sql_detail(self):
        self.search = Mock(search=Mock(side_effect=QueryError("Bağlantı yok\nSorgu: SECRET")))
        app = self.make_app(search=self.search)
        app._active_jobs = 1
        await app._run_search({"AD": "A"})
        self.assertEqual(
            self.dialogs.messages[-1],
            (
                "error",
                "Hata",
                "Arama: veritabanına ulaşılamadı; bağlantı bilgilerini kontrol edin.",
            ),
        )
        self.assertFalse(app._busy)

    async def test_generic_error_is_visible(self):
        self.search = Mock(search=Mock(side_effect=RuntimeError("boom")))
        app = self.make_app(search=self.search)
        app._active_jobs = 1
        await app._run_search({"AD": "A"})
        self.assertEqual(self.dialogs.messages[-1], ("error", "Hata", "Arama: RuntimeError"))


class TestRunFamily(GuiTestCase):
    async def test_success_shows_tree_result_and_resets_status(self):
        app = self.make_app()
        app._active_jobs = 1
        await app._run_family(VALID_TC)
        self.assertEqual(self.dialogs.messages[-1], ("info", "Sonuç", "Kaydedildi: index/a.csv"))
        self.assertEqual(app.status_label.text, STATUS_READY)
        self.assertTrue(app.family_button.enabled)

    async def test_error_is_visible(self):
        self.family = Mock(generate_tree=Mock(side_effect=RuntimeError("yok")))
        app = self.make_app(family=self.family)
        app._active_jobs = 1
        await app._run_family(VALID_TC)
        self.assertEqual(self.dialogs.messages[-1], ("error", "Hata", "Soy ağacı: RuntimeError"))
        self.assertFalse(app._busy)

    async def test_write_failure_logs_no_pii_and_resets_state(self):
        path = "/proje/index/ALİ_YILMAZ.csv"
        family = Mock(
            generate_tree=Mock(side_effect=OSError(f"[Errno 13] Permission denied: '{path}'"))
        )
        app = self.make_app(family=family)
        app._active_jobs = 1
        with self.assertLogs(level="ERROR") as logs:
            await app._run_family(VALID_TC)
        output = "\n".join(logs.output)
        for leaked in ("ALİ", "YILMAZ", path):
            self.assertNotIn(leaked, output)
        self.assertIn("OSError", output)
        self.assertEqual(self.dialogs.messages[-1], ("error", "Hata", "Soy ağacı: OSError"))
        self.assertFalse(app._busy)
        self.assertEqual(app.status_label.text, STATUS_READY)
        self.assertTrue(app.family_button.enabled)

    async def test_export_error_logs_cause_type_without_path(self):
        family = Mock(generate_tree=Mock(side_effect=FamilyExportError("PermissionError")))
        app = self.make_app(family=family)
        app._active_jobs = 1
        with self.assertLogs(level="ERROR") as logs:
            await app._run_family(VALID_TC)
        output = "\n".join(logs.output)
        self.assertIn("FamilyExportError (PermissionError)", output)
        self.assertEqual(
            self.dialogs.messages[-1], ("error", "Hata", "Soy ağacı: FamilyExportError")
        )
        self.assertFalse(app._busy)

    async def test_family_not_found_message(self):
        family = Mock(generate_tree=Mock(return_value="Kayıt bulunamadı."))
        app = self.make_app(family=family)
        app._active_jobs = 1
        await app._run_family(VALID_TC)
        self.assertEqual(self.dialogs.messages[-1], ("info", "Sonuç", "Kayıt bulunamadı."))


class TestBusyIdle(GuiTestCase):
    async def test_set_busy_disables_both_buttons(self):
        app = self.make_app()
        app._set_busy()
        self.assertTrue(app._busy)
        self.assertFalse(app.search_button.enabled)
        self.assertFalse(app.family_button.enabled)

    async def test_set_idle_enables_both_buttons(self):
        app = self.make_app()
        app._set_busy()
        app._set_idle()
        self.assertFalse(app._busy)
        self.assertTrue(app.search_button.enabled)
        self.assertTrue(app.family_button.enabled)

    async def test_busy_clicks_are_ignored(self):
        app = self.make_app()
        app.search_entries["AD"].value = "A"
        app.family_entry.value = VALID_TC
        app._busy = True
        await app._on_search_click()
        await app._on_family_click()
        self.search_service.search.assert_not_called()
        self.family_service.generate_tree.assert_not_called()

    async def test_idle_waits_for_last_job(self):
        app = self.make_app()
        app._active_jobs = 2
        self.assertFalse(app._finish_job())
        self.assertEqual(app._active_jobs, 1)
        self.assertTrue(app._finish_job())
        self.assertEqual(app._active_jobs, 0)


class TestLifecycle(GuiTestCase):
    async def test_destroy_does_not_close_shared_pools(self):
        app = self.make_app()
        with patch("src.gui.DatabaseProvider.closeall") as closeall:
            app.destroy()
        self.assertTrue(app._closed)
        closeall.assert_not_called()

    async def test_closed_app_skips_ui_callbacks(self):
        app = self.make_app()
        app.destroy()
        app._active_jobs = 1
        with patch.object(app, "_set_idle") as idle:
            await app._run_search({"AD": "A"})
        self.assertEqual(self.dialogs.messages, [])
        idle.assert_not_called()

    async def test_run_starts_server_and_registers_shutdown(self):
        app = self.make_app()
        with (
            patch("src.gui.app.on_shutdown") as on_shutdown,
            patch("src.gui.ui.run") as ui_run,
            patch("src.gui.cleanup_index") as cleanup,
            patch("src.gui.ensure_index_dir") as ensure,
            patch("src.gui.DatabaseProvider.closeall") as closeall,
        ):
            app.run(port=9000, show=False)
            on_shutdown.assert_called_once()
            shutdown = on_shutdown.call_args.args[0]
            kwargs = ui_run.call_args.kwargs
            root = kwargs["root"]
            self.assertTrue(callable(root))
            client = Mock()
            with patch.object(app, "_new_client_app", return_value=client):
                root()
            client.build.assert_called_once_with()
            shutdown()
        ensure.assert_called_once_with()
        cleanup.assert_called_once_with(INDEX_DIR)
        client.destroy.assert_called_once_with()
        closeall.assert_called_once_with()
        ui_run.assert_called_once()
        self.assertEqual(
            (kwargs["host"], kwargs["port"], kwargs["show"], kwargs["reload"]),
            ("127.0.0.1", 9000, False, False),
        )

    async def test_run_uses_ui_port_from_config(self):
        app = self.make_app()
        with (
            patch("src.gui.get_ui_port", return_value=9191) as get_port,
            patch("src.gui.app.on_shutdown"),
            patch("src.gui.ui.run") as ui_run,
            patch("src.gui.ensure_index_dir"),
            patch("src.gui.cleanup_index"),
        ):
            app.run(show=False)
        get_port.assert_called_once_with(app.PORT_KEY, app.PORT)
        self.assertEqual(ui_run.call_args.kwargs["port"], 9191)

    async def test_remote_host_requires_explicit_opt_in(self):
        app = self.make_app()
        with (
            patch.dict("os.environ", {}, clear=True),
            patch("src.gui.app.on_shutdown"),
            patch("src.gui.ui.run") as ui_run,
        ):
            with self.assertRaisesRegex(RuntimeError, "DATAPROPHET_ALLOW_REMOTE"):
                app.run(host="0.0.0.0", port=9000, show=False)
            ui_run.assert_not_called()

    async def test_remote_host_allowed_with_opt_in(self):
        app = self.make_app()
        with (
            patch.dict("os.environ", {"DATAPROPHET_ALLOW_REMOTE": "1"}),
            patch("src.gui.app.on_shutdown"),
            patch("src.gui.ui.run") as ui_run,
        ):
            app.run(host="0.0.0.0", port=9000, show=False)
        self.assertEqual(ui_run.call_args.kwargs["host"], "0.0.0.0")

    async def test_remote_host_rejects_non_exact_opt_in_values(self):
        for value in ("0", "false", "", "01", " 1"):
            with self.subTest(value=value):
                app = self.make_app()
                env = {"DATAPROPHET_ALLOW_REMOTE": value}
                with (
                    patch.dict("os.environ", env, clear=True),
                    patch("src.gui.app.on_shutdown"),
                    patch("src.gui.ui.run") as ui_run,
                ):
                    with self.assertRaisesRegex(RuntimeError, "DATAPROPHET_ALLOW_REMOTE"):
                        app.run(host="0.0.0.0", port=9000, show=False)
                    ui_run.assert_not_called()

    async def test_root_factory_creates_independent_controllers(self):
        app = self.make_app()
        with (
            patch("src.gui.ui.run") as ui_run,
            patch("src.gui.app.on_shutdown") as shutdown,
            patch("src.gui.DatabaseProvider.closeall"),
        ):
            app.run(port=9000, show=False)
        root = ui_run.call_args.kwargs["root"]
        shutdown.assert_called_once()
        shutdown_handler = shutdown.call_args.args[0]
        created: list[tuple[Mock, dict]] = []

        def factory(**kwargs):
            client_app = Mock()
            client_app.build = Mock(return_value=None)
            created.append((client_app, kwargs))
            return client_app

        with patch("src.gui.DataProphetApp", side_effect=factory):
            root()
            root()
        self.assertEqual(len(created), 2)
        self.assertIsNot(created[0][0], created[1][0])
        shutdown_handler()
        for client_app, _ in created:
            client_app.destroy.assert_called_once_with()
        self.assertIs(created[0][1]["search_service"], app.search_service)
        self.assertIs(created[0][1]["io_runner"], app._io_runner)
        self.assertIs(created[0][1]["dialogs"], app._dialogs)

    async def test_default_io_runner_is_run_io_bound(self):
        self.make_app()
        service = Mock(search=Mock(return_value=("/tmp/out.csv", 1, 0.5)))
        with patch("src.gui.run.io_bound", new_callable=AsyncMock) as io_bound:
            io_bound.return_value = ("/tmp/out.csv", 1, 0.5)
            app = DataProphetApp(
                search_service=service,
                family_service_factory=lambda: Mock(),
                dialogs=self.dialogs,
            )
            app._active_jobs = 1
            await app._run_search({"AD": "A"})
        io_bound.assert_awaited_once_with(service.search, {"AD": "A"}, limit=DEFAULT_RESULT_LIMIT)


class TestLifecycleContract(GuiTestCase):
    async def test_confirm_latch_is_exclusive_and_releasable(self):
        app = self.make_app()
        self.assertFalse(app._confirming)
        self.assertTrue(app._begin_confirm())
        self.assertFalse(app._begin_confirm())
        app._release_confirm()
        self.assertFalse(app._confirming)
        app._busy = True
        self.assertFalse(app._begin_confirm())
        app._busy = False
        self.assertTrue(app._begin_confirm())
        app._release_confirm()

    async def test_begin_job_warns_and_refuses_while_busy(self):
        app = self.make_app()
        app._busy = True
        self.assertFalse(app._begin_job())
        self.assertEqual(
            self.dialogs.messages,
            [("warn", "Uyarı", "Başka bir iş sürerken arama başlatılamadı.")],
        )
        self.assertEqual(app._active_jobs, 0)

    async def test_begin_job_only_locks_buttons(self):
        app = self.make_app()
        self.assertTrue(app._begin_job())
        self.assertTrue(app._busy)
        self.assertFalse(app.search_button.enabled)
        self.assertFalse(app.family_button.enabled)
        self.assertEqual(app.status_label.text, STATUS_READY)
        self.assertEqual(self.dialogs.messages, [])

    async def test_finish_job_resets_idle_only_on_last_job(self):
        app = self.make_app()
        app._active_jobs = 2
        with patch.object(app, "_set_idle") as idle:
            self.assertFalse(app._finish_job())
            idle.assert_not_called()
            self.assertTrue(app._finish_job())
            idle.assert_called_once_with()
            self.assertTrue(app._finish_job())
            self.assertEqual(idle.call_count, 2)
            app._closed = True
            app._active_jobs = 1
            self.assertTrue(app._finish_job())
            self.assertEqual(idle.call_count, 2)
        self.assertEqual(app._active_jobs, 0)


class TestSearchLifecycle(GuiTestCase):
    async def test_confirm_latch_cleared_after_accept_and_third_click_works(self):
        app = self.make_app(answers=[True, True, True])
        app.search_entries["AD"].value = "A%i"
        for expected in (1, 2, 3):
            await app._on_search_click()
            self.assertTrue(app._begin_confirm())
            app._release_confirm()
            self.assertEqual(app._active_jobs, 0)
            self.assertEqual(self.search_service.search.call_count, expected)
            self.assertFalse(app._busy)
        self.assertEqual(len(self.dialogs.confirmations), 3)

    async def test_busy_during_pending_confirm_warns_and_skips_search(self):
        dialogs = BlockingDialogs()
        service = Mock(search=Mock(return_value=("/tmp/out.csv", 1, 0.5)))
        app = DataProphetApp(
            search_service=service,
            family_service_factory=lambda: Mock(),
            io_runner=inline_io,
            dialogs=dialogs,
        )
        with Client(page("/")):
            app.build()
        app.search_entries["AD"].value = "A%i"
        job = asyncio.create_task(app._on_search_click())
        await dialogs.started.wait()
        app._busy = True
        dialogs.release.set()
        await job
        self.assertEqual(
            dialogs.messages,
            [("warn", "Uyarı", "Başka bir iş sürerken arama başlatılamadı.")],
        )
        service.search.assert_not_called()
        self.assertEqual(app._active_jobs, 0)
        self.assertFalse(app._confirming)


class TestJobOverlap(GuiTestCase):
    async def test_overlapping_jobs_keep_buttons_disabled_until_last_finishes(self):
        io = GatedIo()
        first_gate = io.add_gate()
        second_gate = io.add_gate()
        app = self.make_gated_app(io)
        app._set_busy()
        app._active_jobs = 2
        search_job = asyncio.create_task(app._run_search({"AD": "A"}))
        family_job = asyncio.create_task(app._run_family(VALID_TC))
        await first_gate[0].wait()
        await second_gate[0].wait()

        first_gate[1].set()
        await search_job
        self.assertEqual(app._active_jobs, 1)
        self.assertFalse(app.search_button.enabled)
        self.assertFalse(app.family_button.enabled)

        second_gate[1].set()
        await family_job
        self.assertEqual(app._active_jobs, 0)
        self.assertTrue(app.search_button.enabled)
        self.assertTrue(app.family_button.enabled)
        self.assertEqual(app.status_label.text, STATUS_READY)

    async def test_handlers_increment_active_jobs(self):
        io = GatedIo()
        search_gate = io.add_gate()
        family_gate = io.add_gate()
        app = self.make_gated_app(io)
        app.search_entries["AD"].value = "A"
        app.family_entry.value = VALID_TC

        search_job = asyncio.create_task(app._on_search_click())
        await search_gate[0].wait()
        self.assertEqual(app._active_jobs, 1)
        self.assertTrue(app._busy)
        search_gate[1].set()
        await search_job
        self.assertEqual(app._active_jobs, 0)
        self.assertFalse(app._busy)

        family_job = asyncio.create_task(app._on_family_click())
        await family_gate[0].wait()
        self.assertEqual(app._active_jobs, 1)
        self.assertTrue(app._busy)
        family_gate[1].set()
        await family_job
        self.assertEqual(app._active_jobs, 0)
        self.assertFalse(app._busy)


class TestBrowserDialogs(unittest.IsolatedAsyncioTestCase):
    async def test_confirm_returns_result_and_deletes_dialog(self):
        class FakeDialog:
            def __init__(self):
                self.deleted = False

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def submit(self, value):
                self.submitted = value

            def delete(self):
                self.deleted = True

            def __await__(self):
                async def value():
                    return True

                return value().__await__()

        fake = FakeDialog()
        with Client(page("/")), patch("src.gui.ui.dialog", return_value=fake):
            result = await BrowserDialogs().confirm("Başlık", "İçerik")
        self.assertTrue(result)
        self.assertTrue(fake.deleted)

    async def test_notifications_use_expected_types(self):
        dialogs = BrowserDialogs()
        with patch("src.gui.ui.notify") as notify:
            dialogs.info("T", "M")
            self.assertEqual(notify.call_args.kwargs["type"], "positive")
            dialogs.warn("T", "M")
            self.assertEqual(notify.call_args.kwargs["type"], "warning")
            dialogs.error("T", "M")
            self.assertEqual(notify.call_args.kwargs["type"], "negative")


if __name__ == "__main__":
    unittest.main()
