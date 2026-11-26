import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

from nicegui.client import Client
from nicegui.page import page

from src.gui import DEFAULT_RESULT_LIMIT, STATUS_READY, BrowserDialogs, DataProphetApp
from src.models import SEARCH_FIELDS_MAP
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


class GuiTestCase(unittest.IsolatedAsyncioTestCase):
    def make_app(self, *, answers=(), search=None, family=None):
        self.dialogs = FakeDialogs(*answers)
        self.search_service = search or Mock(search=Mock(return_value=("/tmp/out.csv", 3, 1.5)))
        self.family_service = family or Mock(
            generate_tree=Mock(return_value="Kaydedildi: /tmp/a.csv")
        )
        app = DataProphetApp(
            search_service=self.search_service,
            family_service_factory=lambda: self.family_service,
            io_runner=inline_io,
            dialogs=self.dialogs,
        )
        with Client(page("/")):
            app.build()
        return app


class TestGuiBuild(GuiTestCase):
    async def test_constants_and_layout(self):
        self.assertEqual(STATUS_READY, "Hazır")
        self.assertEqual(DEFAULT_RESULT_LIMIT, 500_000)
        app = self.make_app()
        self.assertEqual(set(app.search_entries), set(SEARCH_FIELDS_MAP.values()))
        self.assertEqual(app.limit_entry.value, str(DEFAULT_RESULT_LIMIT))
        self.assertIsNotNone(app.family_entry)
        self.assertIsNotNone(app.search_button)
        self.assertIsNotNone(app.family_button)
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


class TestSearchClick(GuiTestCase):
    async def test_empty_values_do_not_submit(self):
        app = self.make_app()
        await app._on_search_click()
        self.assertEqual(self.dialogs.confirmations, [])
        self.search_service.search.assert_not_called()
        self.assertFalse(app._busy)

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
        self.assertEqual(self.dialogs.messages[-1], ("info", "Sonuç", "Kaydedildi: /tmp/a.csv"))
        self.assertFalse(app._busy)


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
        self.assertIn("/tmp/out.csv", msg)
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
        self.assertEqual(self.dialogs.messages[-1], ("error", "Hata", "Arama hatası: Bağlantı yok"))
        self.assertFalse(app._busy)

    async def test_generic_error_is_visible(self):
        self.search = Mock(search=Mock(side_effect=RuntimeError("boom")))
        app = self.make_app(search=self.search)
        app._active_jobs = 1
        await app._run_search({"AD": "A"})
        self.assertEqual(self.dialogs.messages[-1], ("error", "Hata", "Arama hatası: boom"))


class TestRunFamily(GuiTestCase):
    async def test_success_shows_tree_result_and_resets_status(self):
        app = self.make_app()
        app._active_jobs = 1
        await app._run_family(VALID_TC)
        self.assertEqual(self.dialogs.messages[-1], ("info", "Sonuç", "Kaydedildi: /tmp/a.csv"))
        self.assertEqual(app.status_label.text, STATUS_READY)
        self.assertTrue(app.family_button.enabled)

    async def test_error_is_visible(self):
        self.family = Mock(generate_tree=Mock(side_effect=RuntimeError("yok")))
        app = self.make_app(family=self.family)
        app._active_jobs = 1
        await app._run_family(VALID_TC)
        self.assertEqual(self.dialogs.messages[-1], ("error", "Hata", "Soy ağacı hatası: yok"))
        self.assertFalse(app._busy)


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
        with patch("src.gui.DatabaseProvider.closeall"):
            app.destroy()
        app._active_jobs = 1
        with patch.object(app, "_set_idle") as idle:
            await app._run_search({"AD": "A"})
        self.assertEqual(self.dialogs.messages, [])
        idle.assert_not_called()

    async def test_run_starts_server_and_registers_shutdown(self):
        app = self.make_app()
        with patch("src.gui.app.on_shutdown") as on_shutdown, patch("src.gui.ui.run") as ui_run:
            app.run(port=9000, show=False)
        on_shutdown.assert_called_once_with(app.destroy)
        ui_run.assert_called_once()
        kwargs = ui_run.call_args.kwargs
        self.assertTrue(callable(kwargs["root"]))
        self.assertEqual(
            (kwargs["host"], kwargs["port"], kwargs["show"], kwargs["reload"]),
            ("127.0.0.1", 9000, False, False),
        )

    async def test_root_factory_creates_independent_controllers(self):
        app = self.make_app()
        with patch("src.gui.ui.run") as ui_run:
            app.run(port=9000, show=False)
        root = ui_run.call_args.kwargs["root"]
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
