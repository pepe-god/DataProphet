import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from tkinter import messagebox, ttk

from .models import SEARCH_FIELDS_MAP
from .services.family import FamilyService
from .services.search import SearchService
from .utils import is_valid_tc

STATUS_READY = "Hazır"


class DataProphetApp:
    """Uygulamanın ana grafik arayüzü ve kontrol birimi."""

    def __init__(self):
        self.root = tk.Tk()
        self.root.title("DataProphet v2.0 - Crystal")
        self.root.geometry("800x700")
        self.executor = ThreadPoolExecutor(max_workers=4)
        self.search_service = SearchService()

        self._setup_styles()
        self._build_ui()

    def _setup_styles(self):
        style = ttk.Style()
        style.theme_use("clam")

        BG_COLOR = "#2d3436"
        ACCENT_BLUE = "#0984e3"

        style.configure("TNotebook", background=BG_COLOR, borderwidth=0)
        style.configure(
            "TNotebook.Tab",
            background="#636e72",
            foreground="white",
            font=("Arial", 10, "bold"),
            padding=[15, 5],
        )
        style.map("TNotebook.Tab", background=[("selected", ACCENT_BLUE)])
        style.configure("TFrame", background=BG_COLOR)
        style.configure("TEntry", fieldbackground="#dfe6e9", font=("Arial", 11))

    def _build_ui(self):
        self.root.configure(bg="#2d3436")

        header = tk.Frame(self.root, bg="#2d3436", height=60)
        header.pack(fill="x")
        tk.Label(
            header,
            text="DATAPROPHET",
            font=("Arial", 18, "bold"),
            bg="#2d3436",
            fg="#00b894",
        ).pack(pady=10)

        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(expand=True, fill="both", padx=15, pady=5)

        # Sekme 1: Gelişmiş Arama
        self.search_frame = ttk.Frame(self.notebook)
        self.notebook.add(self.search_frame, text="  🔍  Gelişmiş Arama  ")
        self._build_search_tab()

        # Sekme 2: Soy Ağacı (FTR)
        self.family_frame = ttk.Frame(self.notebook)
        self.notebook.add(self.family_frame, text="  🌳  Soy Ağacı Sorgula  ")
        self._build_family_tab()

        self.status_var = tk.StringVar(value=STATUS_READY)
        status_bar = tk.Label(
            self.root,
            textvariable=self.status_var,
            bd=1,
            relief=tk.FLAT,
            anchor="w",
            bg="#353b48",
            fg="#dfe6e9",
            font=("Arial", 9, "italic"),
            padx=10,
        )
        status_bar.pack(side="bottom", fill="x")

    def _build_search_tab(self):
        container = tk.Frame(self.search_frame, bg="#2d3436", padx=30, pady=20)
        container.pack(fill="both", expand=True)

        self.search_entries = {}
        for idx, (label, field) in enumerate(SEARCH_FIELDS_MAP.items()):
            row, col = divmod(idx, 2)
            frame = tk.Frame(container, bg="#2d3436")
            frame.grid(row=row, column=col, sticky="ew", padx=15, pady=8)

            tk.Label(
                frame,
                text=f"{label}:",
                width=14,
                anchor="w",
                bg="#2d3436",
                fg="#dfe6e9",
                font=("Arial", 10),
            ).pack(side="left")
            entry = ttk.Entry(frame, width=22)
            entry.pack(side="right", fill="x", expand=True)
            self.search_entries[field] = entry

        # Buton, alanların bittiği satırın hemen altına yerleşir
        next_row = (len(SEARCH_FIELDS_MAP) + 1) // 2
        self.search_button = tk.Button(
            container,
            text="ARAMAYI BAŞLAT",
            bg="#00b894",
            fg="white",
            font=("Arial", 11, "bold"),
            height=2,
            bd=0,
            cursor="hand2",
            command=self._on_search_click,
        )
        self.search_button.grid(row=next_row, column=0, columnspan=2, pady=40, sticky="ew")

    def _build_family_tab(self):
        container = tk.Frame(self.family_frame, bg="#2d3436", pady=60)
        container.pack(fill="both", expand=True)

        tk.Label(
            container,
            text="TC KİMLİK NUMARASI",
            font=("Arial", 12, "bold"),
            bg="#2d3436",
            fg="#dfe6e9",
        ).pack(pady=10)

        entry_frame = tk.Frame(container, bg="#353b48", padx=2, pady=2)
        entry_frame.pack(pady=10)

        self.family_entry = tk.Entry(
            entry_frame,
            font=("Arial", 18),
            justify="center",
            bg="#dfe6e9",
            fg="#2d3436",
            bd=0,
            width=18,
        )
        self.family_entry.pack(padx=2, pady=2)
        self.family_entry.bind("<Return>", lambda e: self._on_family_click())

        self.family_button = tk.Button(
            container,
            text="SOY AĞACINI ÇIKAR",
            bg="#0984e3",
            fg="white",
            font=("Arial", 11, "bold"),
            height=2,
            width=30,
            bd=0,
            cursor="hand2",
            command=self._on_family_click,
        )
        self.family_button.pack(pady=40)

    def _set_busy(self):
        """İş sürerken butonları kilitler."""
        self.search_button.config(state="disabled")
        self.family_button.config(state="disabled")

    def _set_idle(self):
        """İş bitince durum çubuğunu ve butonları eski haline getirir."""
        self.status_var.set(STATUS_READY)
        self.search_button.config(state="normal")
        self.family_button.config(state="normal")

    def _on_search_click(self):
        conds = {}
        for k, v in self.search_entries.items():
            val = v.get().strip()
            if val:
                conds[k] = val
        if not conds:
            return
        if any("%" in val for val in conds.values()) and not messagebox.askyesno(
            "Geniş Tarama",
            "Kriterlerden biri '%' içeriyor; bu tüm tabloyu tarar (108M satır).\nDevam edilsin mi?",
        ):
            return
        self._set_busy()
        self.status_var.set("Arama yapılıyor...")
        self.executor.submit(self._run_search, conds)

    def _on_family_click(self):
        tc = self.family_entry.get().strip()
        if not is_valid_tc(tc):
            messagebox.showwarning("Hata", "Geçersiz TC Numarası!")
            return
        self._set_busy()
        self.status_var.set("Soy ağacı hazırlanıyor...")
        self.executor.submit(self._run_family, tc)

    def _run_search(self, conds):
        try:
            _, c, d = self.search_service.search(conds)
            msg = f"{c} kayıt bulundu.\nSüre: {d:.2f}s"
            if c >= 500_000:
                msg += "\n\nDikkat: büyük sonuç kümesi, görüntüleme yavaş olabilir."
            self.root.after(
                0,
                lambda m=msg: messagebox.showinfo("Tamamlandı", m),
            )
        except Exception as exc:
            msg = str(exc)
            self.root.after(0, lambda m=msg: messagebox.showerror("Hata", f"Arama hatası: {m}"))
        finally:
            self.root.after(0, self._set_idle)

    def _run_family(self, tc):
        try:
            res = FamilyService().generate_tree(tc)
            self.root.after(0, lambda: messagebox.showinfo("Sonuç", res))
        except Exception as exc:
            msg = str(exc)
            self.root.after(0, lambda m=msg: messagebox.showerror("Hata", f"Soy ağacı hatası: {m}"))
        finally:
            self.root.after(0, self._set_idle)

    def destroy(self):
        self.executor.shutdown(wait=False)

    def run(self):
        self.root.mainloop()
        self.destroy()
