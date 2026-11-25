import importlib
import sys
import unittest
from unittest.mock import Mock, patch

from src.gui import DEFAULT_RESULT_LIMIT, STATUS_READY, DataProphetApp
from src.models import SEARCH_FIELDS_MAP

VALID_TC = "12345678901"


class FakeRoot:
    """mainloop/after yerine çağrıları kaydeden sahte kök pencere."""

    def __init__(self):
        self.after_calls = []
        self.events = []

    def after(self, delay, callback):
        self.after_calls.append((delay, callback))

    def mainloop(self):
        self.events.append("mainloop")

    def run_pending(self):
        pending, self.after_calls = self.after_calls, []
        for _, callback in pending:
            callback()
        return len(pending)


class FakeEntry:
    def __init__(self, value=""):
        self.value = value

    def get(self):
        return self.value


class FakeButton:
    def __init__(self):
        self.states = []

    def config(self, **kwargs):
        self.states.append(kwargs["state"])

    @property
    def state(self):
        return self.states[-1] if self.states else None


class FakeVar:
    def __init__(self, value=""):
        self.value = value

    def set(self, value):
        self.value = value

    def get(self):
        return self.value


class FakeExecutor:
    def __init__(self):
        self.submitted = []
        self.shutdowns = []

    def submit(self, fn, *args):
        self.submitted.append((fn, args))

    def shutdown(self, wait=True):
        self.shutdowns.append(wait)


class GuiTestCase(unittest.TestCase):
    def make_app(self, entries=None, family_value=""):
        app = object.__new__(DataProphetApp)
        app.root = FakeRoot()
        app.executor = FakeExecutor()
        app.search_service = Mock()
        app.search_entries = {} if entries is None else entries
        app.family_entry = FakeEntry(family_value)
        app.search_button = FakeButton()
        app.family_button = FakeButton()
        app.status_var = FakeVar(STATUS_READY)
        app.limit_entry = FakeEntry(str(DEFAULT_RESULT_LIMIT))  # ty: ignore[invalid-assignment]
        app._closed = False
        return app


class TestGuiLayout(unittest.TestCase):
    def test_search_fields_fit_ten_rows(self):
        self.assertEqual((len(SEARCH_FIELDS_MAP) + 1) // 2, 10)

    def test_import_does_not_create_tk_window(self):
        import tkinter as tk

        self.assertIsNone(tk._default_root)
        module = importlib.import_module("src.gui")
        self.assertTrue(hasattr(module, "DataProphetApp"))
        self.assertIsNone(tk._default_root)

    def test_import_is_idempotent(self):
        first = importlib.import_module("src.gui")
        second = importlib.import_module("src.gui")
        self.assertIs(first, second)
        self.assertIn("src.gui", sys.modules)
        self.assertEqual(second.STATUS_READY, "Hazır")


class TestGuiBuild(GuiTestCase):
    def build(self):
        with (
            patch("src.gui.tk") as tk_mock,
            patch("src.gui.ttk"),
            patch("src.gui.ThreadPoolExecutor") as pool_cls,
            patch("src.gui.SearchService") as search_cls,
        ):
            app = DataProphetApp()
        return app, tk_mock, pool_cls, search_cls

    def test_init_configures_window_and_services(self):
        app, tk_mock, pool_cls, search_cls = self.build()

        app.root.title.assert_called_once_with("DataProphet v2.0 - Crystal")
        app.root.geometry.assert_called_once_with("800x700")
        app.root.configure.assert_called_once_with(bg="#2d3436")
        pool_cls.assert_called_once_with(max_workers=4)
        search_cls.assert_called_once_with()

    def test_build_ui_creates_one_entry_per_search_field(self):
        app, tk_mock, _, _ = self.build()

        self.assertEqual(list(app.search_entries), list(SEARCH_FIELDS_MAP.values()))
        labels = [call.kwargs.get("text") for call in tk_mock.Label.call_args_list]
        self.assertIn("DATAPROPHET", labels)

    def test_build_ui_adds_two_tabs_and_wires_buttons(self):
        app, tk_mock, _, _ = self.build()

        self.assertEqual(app.notebook.add.call_count, 2)
        tab_texts = [call.kwargs["text"] for call in app.notebook.add.call_args_list]
        self.assertIn("  🔍  Gelişmiş Arama  ", tab_texts)
        self.assertIn("  🌳  Soy Ağacı Sorgula  ", tab_texts)

        commands = [
            call.kwargs["command"]
            for call in tk_mock.Button.call_args_list
            if "command" in call.kwargs
        ]
        self.assertEqual(len(commands), 2)
        self.assertIn(app._on_search_click, commands)
        self.assertIn(app._on_family_click, commands)

    def test_build_ui_sets_ready_status_bar(self):
        app, tk_mock, _, _ = self.build()

        tk_mock.StringVar.assert_called_once_with(value=STATUS_READY)
        self.assertIs(app.status_var, tk_mock.StringVar.return_value)
        status_label = tk_mock.Label.call_args_list[-1]
        self.assertIs(status_label.kwargs["textvariable"], app.status_var)


class TestSearchClick(GuiTestCase):
    def test_empty_values_do_not_submit(self):
        app = self.make_app({"AD": FakeEntry("   "), "SOYAD": FakeEntry("")})
        with patch("src.gui.messagebox") as box:
            app._on_search_click()

        self.assertEqual(app.executor.submitted, [])
        box.askyesno.assert_not_called()
        self.assertEqual(app.status_var.get(), STATUS_READY)
        self.assertIsNone(app.search_button.state)

    def test_values_are_stripped_and_blank_ones_dropped(self):
        app = self.make_app({"AD": FakeEntry("  Ali  "), "SOYAD": FakeEntry("   ")})
        with patch("src.gui.messagebox") as box:
            app._on_search_click()

        self.assertEqual(len(app.executor.submitted), 1)
        fn, args = app.executor.submitted[0]
        self.assertEqual(fn, app._run_search)
        self.assertEqual(args, ({"AD": "Ali"}, 500_000))
        box.askyesno.assert_not_called()
        self.assertEqual(app.status_var.get(), "Arama yapılıyor...")
        self.assertEqual(app.search_button.state, "disabled")
        self.assertEqual(app.family_button.state, "disabled")

    def test_percent_asks_for_confirmation(self):
        app = self.make_app({"AD": FakeEntry(" % ")})  # kırpılınca '%' kalır
        with patch("src.gui.messagebox") as box:
            box.askyesno.return_value = True
            app._on_search_click()

        box.askyesno.assert_called_once()
        self.assertEqual(box.askyesno.call_args.args[0], "Geniş Tarama")
        self.assertIn("108M satır", box.askyesno.call_args.args[1])
        self.assertEqual(app.executor.submitted[0][1], ({"AD": "%"}, 500_000))

    def test_rejected_confirmation_does_not_submit(self):
        app = self.make_app({"AD": FakeEntry("%ali%")})
        with patch("src.gui.messagebox") as box:
            box.askyesno.return_value = False
            app._on_search_click()

        self.assertEqual(app.executor.submitted, [])
        self.assertEqual(app.status_var.get(), STATUS_READY)
        self.assertIsNone(app.search_button.state)

    def test_percent_inside_wider_value_still_prompts(self):
        app = self.make_app({"AD": FakeEntry("A%i")})
        with patch("src.gui.messagebox") as box:
            box.askyesno.return_value = True
            app._on_search_click()

        box.askyesno.assert_called_once()
        self.assertEqual(app.executor.submitted[0][1], ({"AD": "A%i"}, 500_000))


class TestFamilyClick(GuiTestCase):
    def test_invalid_tc_warns_and_does_not_submit(self):
        for bad in ("123", "", "1234567890a", "00000000000"):
            with self.subTest(tc=bad):
                app = self.make_app(family_value=bad)
                with patch("src.gui.messagebox") as box:
                    app._on_family_click()

                box.showwarning.assert_called_once_with("Hata", "Geçersiz TC Numarası!")
                self.assertEqual(app.executor.submitted, [])
                self.assertEqual(app.status_var.get(), STATUS_READY)

    def test_valid_tc_is_stripped_and_submitted(self):
        app = self.make_app(family_value=f"  {VALID_TC}  ")
        with patch("src.gui.messagebox") as box:
            app._on_family_click()

        box.showwarning.assert_not_called()
        fn, args = app.executor.submitted[0]
        self.assertEqual(fn, app._run_family)
        self.assertEqual(args, (VALID_TC,))
        self.assertEqual(app.status_var.get(), "Soy ağacı hazırlanıyor...")
        self.assertEqual(app.search_button.state, "disabled")
        self.assertEqual(app.family_button.state, "disabled")


class TestRunSearch(GuiTestCase):
    def test_success_message_is_deferred_to_ui_thread(self):
        app = self.make_app()
        app.search_service.search.return_value = ("index/arama.csv", 42, 1.2349)
        with patch("src.gui.messagebox") as box:
            app._run_search({"AD": "Ali"})
            box.showinfo.assert_not_called()

            self.assertEqual(app.root.run_pending(), 2)
            box.showinfo.assert_called_once_with(
                "Tamamlandı", "42 kayıt bulundu.\nSüre: 1.23s\nDosya: index/arama.csv"
            )
            box.showerror.assert_not_called()

        app.search_service.search.assert_called_once_with({"AD": "Ali"}, limit=500_000)
        self.assertEqual(app.status_var.get(), STATUS_READY)
        self.assertEqual(app.search_button.state, "normal")
        self.assertEqual(app.family_button.state, "normal")

    def test_large_result_adds_warning(self):
        app = self.make_app()
        app.search_service.search.return_value = ([], 500_001, 2.0)
        with patch("src.gui.messagebox") as box:
            app._run_search({"AD": "%"})
            app.root.run_pending()

        message = box.showinfo.call_args.args[1]
        self.assertTrue(message.startswith("500001 kayıt bulundu.\nSüre: 2.00s"))
        self.assertIn("Dikkat: büyük sonuç kümesi", message)

    def test_exact_threshold_adds_warning(self):
        app = self.make_app()
        app.search_service.search.return_value = ([], 500_000, 2.0)
        with patch("src.gui.messagebox") as box:
            app._run_search({})
            app.root.run_pending()

        self.assertIn("Dikkat: büyük sonuç kümesi", box.showinfo.call_args.args[1])

    def test_just_below_threshold_has_no_warning(self):
        app = self.make_app()
        app.search_service.search.return_value = ([], 499_999, 2.0)
        with patch("src.gui.messagebox") as box:
            app._run_search({})
            app.root.run_pending()

        message = box.showinfo.call_args.args[1]
        self.assertNotIn("Dikkat", message)

    def test_error_is_reported_and_idle_still_runs(self):
        app = self.make_app()
        app.search_service.search.side_effect = ValueError("boom")
        with patch("src.gui.messagebox") as box:
            app._run_search({"AD": "Ali"})
            box.showerror.assert_not_called()

            self.assertEqual([delay for delay, _ in app.root.after_calls], [0, 0])
            app.root.run_pending()
            box.showerror.assert_called_once_with("Hata", "Arama hatası: boom")
            box.showinfo.assert_not_called()

        self.assertEqual(app.status_var.get(), STATUS_READY)
        self.assertEqual(app.search_button.state, "normal")
        self.assertEqual(app.family_button.state, "normal")

    def test_idle_is_scheduled_after_message(self):
        app = self.make_app()
        app.search_service.search.return_value = ([], 1, 0.5)
        with patch("src.gui.messagebox"):
            app._run_search({})

        self.assertEqual([delay for delay, _ in app.root.after_calls], [0, 0])


class TestRunFamily(GuiTestCase):
    def test_success_shows_tree_and_resets_status(self):
        app = self.make_app()
        app.status_var.set("Soy ağacı hazırlanıyor...")
        with (
            patch("src.gui.FamilyService") as family_cls,
            patch("src.gui.messagebox") as box,
        ):
            family_cls.return_value.generate_tree.return_value = "AĞAÇ"
            app._run_family(VALID_TC)
            box.showinfo.assert_not_called()
            self.assertEqual([delay for delay, _ in app.root.after_calls], [0, 0])

            self.assertEqual(app.root.run_pending(), 2)
            box.showinfo.assert_called_once_with("Sonuç", "AĞAÇ")

        family_cls.assert_called_once_with()
        family_cls.return_value.generate_tree.assert_called_once_with(VALID_TC)
        self.assertEqual(app.status_var.get(), STATUS_READY)
        self.assertEqual(app.search_button.state, "normal")

    def test_error_shows_error_and_resets_status(self):
        app = self.make_app()
        with (
            patch("src.gui.FamilyService") as family_cls,
            patch("src.gui.messagebox") as box,
        ):
            family_cls.return_value.generate_tree.side_effect = RuntimeError("yok")
            app._run_family(VALID_TC)
            self.assertEqual([delay for delay, _ in app.root.after_calls], [0, 0])
            app.root.run_pending()

            box.showerror.assert_called_once_with("Hata", "Soy ağacı hatası: yok")
            box.showinfo.assert_not_called()

        self.assertEqual(app.status_var.get(), STATUS_READY)
        self.assertEqual(app.search_button.state, "normal")
        self.assertEqual(app.family_button.state, "normal")


class TestBusyIdle(GuiTestCase):
    def test_set_busy_disables_both_buttons(self):
        app = self.make_app()
        app.status_var.set("Arama yapılıyor...")
        app._set_busy()

        self.assertEqual(app.search_button.states, ["disabled"])
        self.assertEqual(app.family_button.states, ["disabled"])
        self.assertEqual(app.status_var.get(), "Arama yapılıyor...")

    def test_set_idle_restores_buttons_and_status_text(self):
        app = self.make_app()
        app.status_var.set("Arama yapılıyor...")
        app._set_idle()

        self.assertEqual(app.status_var.get(), "Hazır")
        self.assertEqual(app.search_button.states, ["normal"])
        self.assertEqual(app.family_button.states, ["normal"])

    def test_click_works_after_idle(self):
        app = self.make_app({"AD": FakeEntry("Ali")})
        app._set_busy()
        app._set_idle()
        self.assertFalse(app._busy)
        with patch("src.gui.messagebox"):
            app._on_search_click()
        self.assertEqual(len(app.executor.submitted), 1)


class TestLifecycle(GuiTestCase):
    def test_destroy_shuts_down_executor_and_pools(self):
        app = self.make_app()
        with patch("src.gui.DatabaseProvider.closeall") as closeall:
            app.destroy()

        self.assertEqual(app.executor.shutdowns, [True])
        closeall.assert_called_once_with()
        self.assertTrue(app._closed)

    def test_run_starts_mainloop_then_destroys(self):
        app = self.make_app()
        app.destroy = lambda: app.root.events.append("destroy")
        app.run()

        self.assertEqual(app.root.events, ["mainloop", "destroy"])


class TestGuiHardening(GuiTestCase):
    def test_busy_click_is_ignored(self):
        app = self.make_app({"AD": FakeEntry("Ali")})
        app._set_busy()
        with patch("src.gui.messagebox"):
            app._on_search_click()
        self.assertEqual(app.executor.submitted, [])

    def test_family_return_while_busy_is_ignored(self):
        app = self.make_app(family_value=VALID_TC)
        app._set_busy()
        with patch("src.gui.messagebox"):
            app._on_family_click()
        self.assertEqual(app.executor.submitted, [])

    def test_unlimited_cancelled_before_submit(self):
        app = self.make_app({"SOYAD": FakeEntry("YILMAZ")})
        app.limit_entry = FakeEntry("0")
        with patch("src.gui.messagebox") as box:
            box.askyesno.return_value = False
            app._on_search_click()
        self.assertEqual(app.executor.submitted, [])
        box.askyesno.assert_called_once()

    def test_limit_is_passed_to_search(self):
        app = self.make_app({"AD": FakeEntry("Ali")})
        app.limit_entry = FakeEntry("100")
        with patch("src.gui.messagebox"):
            app._on_search_click()
        _, args = app.executor.submitted[0]
        self.assertEqual(args, ({"AD": "Ali"}, 100))

    def test_negative_limit_asks_confirmation(self):
        app = self.make_app({"AD": FakeEntry("Ali")})
        app.limit_entry = FakeEntry("-1")
        with patch("src.gui.messagebox") as box:
            box.askyesno.return_value = False
            app._on_search_click()
        self.assertEqual(app.executor.submitted, [])
        box.askyesno.assert_called_once()

    def test_query_text_is_hidden_from_error_modal(self):
        from src.services.base import QueryError

        app = self.make_app()
        app.search_service.search.side_effect = QueryError("x\nSorgu: SELECT TC FROM 109m")
        with patch("src.gui.messagebox") as box:
            app._run_search({})
            app.root.run_pending()
        message = box.showerror.call_args.args[1]
        self.assertNotIn("Sorgu:", message)
        self.assertIn("x", message)

    def test_worker_skips_ui_after_window_destroy(self):
        app = self.make_app()
        app._closed = True
        with patch("src.gui.messagebox"):
            app._run_search({})
        self.assertEqual(app.root.after_calls, [])

    def test_idle_waits_for_last_job(self):
        app = self.make_app()
        app._active_jobs = 2
        app.search_service.search.return_value = ("f", 1, 0.0)
        with patch("src.gui.messagebox"):
            app._run_search({})
        self.assertEqual(len(app.root.after_calls), 1)


if __name__ == "__main__":
    unittest.main()
