import asyncio
import os
import unittest
from unittest.mock import AsyncMock, Mock, patch

from nicegui.client import Client
from nicegui.elements.label import Label
from nicegui.page import page

from src.gui import (
    DEFAULT_RESULT_LIMIT,
    FAMILY_HINT,
    SEARCH_HINT,
    STATUS_READY,
    BrowserDialogs,
    DataProphetApp,
)
from src.models import SEARCH_FIELDS_MAP
from src.paths import INDEX_TTL_ENV
from src.services.base import QueryError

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
    def make_app(self, *, answers=(), search=None, family=None, io_runner=inline_io):
        self.dialogs = FakeDialogs(*answers)
        self.search_service = search or Mock(search=Mock(return_value=("/tmp/out.csv", 3, 1.5)))
        self.family_service = family or Mock(
            generate_tree=Mock(return_value="Kaydedildi: /tmp/a.csv")
        )
        app = DataProphetApp(
            search_service=self.search_service,
            family_service_factory=lambda: self.family_service,
            io_runner=io_runner,
            dialogs=self.dialogs,
        )
        with Client(page("/")):
            app.build()
        self.addCleanup(app._release_csv_routes)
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

    async def test_requested_limit_variants(self):
        app = self.make_app()
        self.assertEqual(app._requested_limit(), DEFAULT_RESULT_LIMIT)
        app.limit_entry.value = "1000"
        self.assertEqual(app._requested_limit(), 1000)
        app.limit_entry.value = "sınırsız"
        self.assertIsNone(app._requested_limit())
        app.limit_entry.value = "unlimited"
        self.assertIsNone(app._requested_limit())
        app.limit_entry.value = "abc"
        self.assertEqual(app._requested_limit(), DEFAULT_RESULT_LIMIT)
        app.limit_entry.value = "0"
        self.assertIsNone(app._requested_limit())

    async def test_valid_limit_values_do_not_warn(self):
        app = self.make_app()
        for value in ("", "1000", "sınırsız", "unlimited", "0", "-5"):
            app.limit_entry.value = value
            app._requested_limit()
        self.assertEqual(self.dialogs.messages, [])

    async def test_turkish_limit_separators_normalize(self):
        app = self.make_app()
        for raw, expected in (
            ("1.000", 1000),
            ("1.000.000", 1_000_000),
            ("1 000", 1000),
            ("1\u00a0000", 1000),
        ):
            app.limit_entry.value = raw
            self.assertEqual(app._requested_limit(), expected)
        self.assertEqual(self.dialogs.messages, [])

    async def test_decimal_like_limit_still_warns(self):
        app = self.make_app()
        app.limit_entry.value = "1.5"
        self.assertEqual(app._requested_limit(), DEFAULT_RESULT_LIMIT)
        self.assertEqual(self.dialogs.messages[0][:2], ("warn", "Geçersiz satır sınırı"))

    async def test_csv_link_starts_hidden(self):
        app = self.make_app()
        self.assertIsNotNone(app.result_link)
        self.assertFalse(app.result_link.visible)

    async def test_keyboard_hints_rendered(self):
        app = self.make_app()
        labels = [
            element.text
            for element in app.search_button.client.elements.values()
            if isinstance(element, Label)
        ]
        self.assertIn(SEARCH_HINT, labels)
        self.assertIn(FAMILY_HINT, labels)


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
        self.assertEqual(self.dialogs.messages[-1], ("info", "Sonuç", "Kaydedildi: a.csv"))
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
        self.assertIn("Dosya: out.csv", msg)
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

    async def test_success_offers_clickable_csv_link(self):
        url = "/csv/token/out.csv"
        with patch("src.gui.app.add_static_file", return_value=url) as add_static:
            app = self.make_app()
            app._active_jobs = 1
            await app._run_search({"AD": "A"}, 10)
        add_static.assert_called_once()
        kwargs = add_static.call_args.kwargs
        self.assertEqual(kwargs["local_file"], "/tmp/out.csv")
        self.assertRegex(kwargs["url_path"], r"^/csv/[A-Za-z0-9_-]{43}/out\.csv$")
        self.assertFalse(kwargs["strict"])
        self.assertEqual(kwargs["max_cache_age"], 0)
        link = app.result_link
        self.assertTrue(link.visible)
        self.assertEqual(link.props["href"], url)
        self.assertIn("out.csv", link.text)
        level, title, msg = self.dialogs.messages[-1]
        self.assertEqual((level, title), ("info", "Tamamlandı"))
        self.assertIn("Dosya: out.csv", msg)

    async def test_hiding_link_revokes_static_route(self):
        url = "/csv/tok/out.csv"
        with (
            patch("src.gui.app.add_static_file", return_value=url),
            patch("src.gui.app.remove_route") as remove_route,
        ):
            app = self.make_app()
            app._active_jobs = 1
            await app._run_search({"AD": "A"})
            remove_route.assert_not_called()
            app._hide_csv_link()
        remove_route.assert_called_once_with(url)
        self.assertEqual(app._csv_urls, {})

    async def test_csv_link_failure_does_not_mask_success(self):
        with patch("src.gui.app.add_static_file", side_effect=RuntimeError("route yok")):
            app = self.make_app()
            app._active_jobs = 1
            with self.assertRaises(RuntimeError):
                await app._run_search({"AD": "A"}, 10)
        self.assertEqual(self.dialogs.messages[-1][:2], ("info", "Tamamlandı"))
        self.assertFalse(any(message[0] == "error" for message in self.dialogs.messages))

    async def test_error_does_not_offer_csv_link(self):
        search = Mock(search=Mock(side_effect=RuntimeError("boom")))
        with patch("src.gui.app.add_static_file") as add_static:
            app = self.make_app(search=search)
            app._active_jobs = 1
            await app._run_search({"AD": "A"})
        add_static.assert_not_called()
        self.assertFalse(app.result_link.visible)
        self.assertEqual(self.dialogs.messages[-1][0], "error")

    async def test_failed_search_hides_previous_csv_link(self):
        search = Mock(search=Mock(side_effect=[("/tmp/out.csv", 3, 1.5), RuntimeError("boom")]))
        with patch("src.gui.app.add_static_file", return_value="/_nicegui/auto/static/tok/out.csv"):
            app = self.make_app(search=search)
            app._active_jobs = 1
            await app._run_search({"AD": "A"})
            self.assertTrue(app.result_link.visible)
            app._active_jobs = 1
            await app._run_search({"AD": "B"})
        self.assertFalse(app.result_link.visible)
        self.assertEqual(self.dialogs.messages[-1], ("error", "Hata", "Arama hatası: RuntimeError"))

    async def test_query_error_hides_sql_detail(self):
        self.search = Mock(search=Mock(side_effect=QueryError("Bağlantı yok\nSorgu: SECRET")))
        app = self.make_app(search=self.search)
        app._active_jobs = 1
        await app._run_search({"AD": "A"})
        self.assertEqual(self.dialogs.messages[-1], ("error", "Hata", "Arama hatası: QueryError"))
        self.assertFalse(app._busy)

    async def test_generic_error_is_visible(self):
        self.search = Mock(search=Mock(side_effect=RuntimeError("boom")))
        app = self.make_app(search=self.search)
        app._active_jobs = 1
        await app._run_search({"AD": "A"})
        self.assertEqual(self.dialogs.messages[-1], ("error", "Hata", "Arama hatası: RuntimeError"))


class TestRunFamily(GuiTestCase):
    async def test_success_shows_tree_result_and_resets_status(self):
        app = self.make_app()
        app._active_jobs = 1
        await app._run_family(VALID_TC)
        self.assertEqual(self.dialogs.messages[-1], ("info", "Sonuç", "Kaydedildi: a.csv"))
        self.assertEqual(app.status_label.text, STATUS_READY)
        self.assertTrue(app.family_button.enabled)

    async def test_error_is_visible(self):
        self.family = Mock(generate_tree=Mock(side_effect=RuntimeError("yok")))
        app = self.make_app(family=self.family)
        app._active_jobs = 1
        await app._run_family(VALID_TC)
        self.assertEqual(
            self.dialogs.messages[-1], ("error", "Hata", "Soy ağacı hatası: RuntimeError")
        )
        self.assertFalse(app._busy)

    async def test_family_run_replaces_previous_csv_link(self):
        with (
            patch("src.gui.app.add_static_file", return_value="/csv/tok/out.csv"),
            patch("src.gui.app.remove_route") as remove_route,
        ):
            app = self.make_app()
            app._active_jobs = 1
            await app._run_search({"AD": "A"})
            self.assertTrue(app.result_link.visible)
            app._active_jobs = 1
            await app._run_family(VALID_TC)
        remove_route.assert_called_once_with("/csv/tok/out.csv")
        self.assertTrue(app.result_link.visible)
        self.assertIn("a.csv", app.result_link.text)

    async def test_family_not_found_does_not_offer_csv(self):
        family = Mock(generate_tree=Mock(return_value="Kayıt bulunamadı."))
        with patch("src.gui.app.add_static_file") as add_static:
            app = self.make_app(family=family)
            app._active_jobs = 1
            await app._run_family(VALID_TC)
        add_static.assert_not_called()
        self.assertFalse(app.result_link.visible)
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
    async def test_destroy_closes_pools(self):
        app = self.make_app()
        with patch("src.gui.DatabaseProvider.closeall") as closeall:
            app.destroy()
        self.assertTrue(app._closed)
        closeall.assert_called_once_with()

    async def test_closed_app_skips_ui_callbacks(self):
        app = self.make_app()
        with (
            patch("src.gui.DatabaseProvider.closeall"),
            patch("src.gui.app.add_static_file") as add_static,
        ):
            app.destroy()
            app._active_jobs = 1
            with patch.object(app, "_set_idle") as idle:
                await app._run_search({"AD": "A"})
        self.assertEqual(self.dialogs.messages, [])
        idle.assert_not_called()
        add_static.assert_not_called()
        self.assertFalse(app.result_link.visible)

    async def test_destroy_revokes_csv_routes(self):
        url = "/csv/tok/out.csv"
        with (
            patch("src.gui.app.add_static_file", return_value=url),
            patch("src.gui.app.remove_route") as remove_route,
            patch("src.gui.DatabaseProvider.closeall"),
        ):
            app = self.make_app()
            app._active_jobs = 1
            await app._run_search({"AD": "A"})
            app.destroy()
        remove_route.assert_called_once_with(url)

    async def test_run_starts_server_and_registers_shutdown(self):
        app = self.make_app()
        with (
            patch("src.gui.app.on_shutdown") as on_shutdown,
            patch("src.gui.ui.run") as ui_run,
            patch("src.gui.cleanup_index") as cleanup,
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
        cleanup.assert_called_once()
        self.assertEqual(cleanup.call_args.kwargs, {"ttl_days": None})
        client.destroy.assert_called_once_with()
        ui_run.assert_called_once()
        self.assertEqual(
            (kwargs["host"], kwargs["port"], kwargs["show"], kwargs["reload"]),
            ("127.0.0.1", 9000, False, False),
        )

    async def test_run_applies_ttl_from_environment(self):
        app = self.make_app()
        with (
            patch.dict(os.environ, {INDEX_TTL_ENV: "7"}),
            patch("src.gui.app.on_shutdown"),
            patch("src.gui.ui.run"),
            patch("src.gui.cleanup_index") as cleanup,
        ):
            app.run(port=9000, show=False)
        self.assertEqual(cleanup.call_args.kwargs, {"ttl_days": 7.0})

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
        with patch("src.gui.ui.run") as ui_run, patch("src.gui.app.on_shutdown") as shutdown:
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
    async def test_new_search_revokes_previous_route(self):
        with (
            patch("src.gui.app.add_static_file", return_value="/csv/tok/out.csv") as add_static,
            patch("src.gui.app.remove_route") as remove_route,
        ):
            app = self.make_app()
            app._active_jobs = 1
            await app._run_search({"AD": "A"})
            app._active_jobs = 1
            await app._run_search({"AD": "B"})
        self.assertEqual(add_static.call_count, 2)
        remove_route.assert_called_once_with("/csv/tok/out.csv")
        self.assertTrue(app.result_link.visible)
        self.assertEqual(app.result_link.props["href"], "/csv/tok/out.csv")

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
