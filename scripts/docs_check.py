"""README/todo dokümantasyon sapması kapısı (stdlib; DB/network yok)."""

import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

LEGACY_TERMS = re.compile(
    r"messagebox|executor\.submit|executor\.shutdown|root\.after|\btk\w*|status_var|askyesno",
    re.IGNORECASE,
)
LEGACY_LABEL = re.compile(r"eski\s+tk\s+dönemi", re.IGNORECASE)
URL_PORT = re.compile(r"http://localhost:(\d+)")
RUN_COMMAND = re.compile(r"(?<![\w-])uv\s+run\s+([A-Za-z][\w-]*)(?![\w-])")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _port_of(text: str, class_name: str) -> str | None:
    """Sınıf bloğundaki PORT sabitini döndürür; BaseApp.PORT karışmasın."""
    block = re.search(
        rf"^class {re.escape(class_name)}\b[^\n]*:(?P<body>.*?)(?=^class |\Z)",
        text,
        re.MULTILINE | re.DOTALL,
    )
    if block is None:
        return None
    port = re.search(
        r"^\s+PORT(?:\s*:\s*int)?\s*=\s*(\d+)\s*$",
        block.group("body"),
        re.MULTILINE,
    )
    return port.group(1) if port else None


def _target_file(root: Path, module: str) -> Path | None:
    relative = Path(*module.split("."))
    for candidate in (root / relative.with_suffix(".py"), root / relative / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


def _command_port_pairs(lines: list[str]) -> list[tuple[str, str | None]]:
    """Her 'uv run <ad>' için en çok 3 satır sonrasındaki localhost portunu eşler.

    Araya başka bir komut girerse önceki komut eşleşmemiş sayılır; komut
    bağlamı dışındaki/uzaktaki URL'ler yok sayılır.
    """
    events: list[tuple[int, int, str, str]] = []
    for number, line in enumerate(lines):
        for match in RUN_COMMAND.finditer(line):
            events.append((number, match.start(), "run", match.group(1)))
        for match in URL_PORT.finditer(line):
            events.append((number, match.start(), "port", match.group(1)))
    events.sort(key=lambda event: (event[0], event[1]))

    pairs: list[tuple[str, str | None]] = []
    pending: tuple[str, int] | None = None
    for number, _, kind, value in events:
        if kind == "run":
            if pending is not None:
                pairs.append((pending[0], None))
            pending = (value, number)
        elif pending is not None and number - pending[1] <= 3:
            pairs.append((pending[0], value))
            pending = None
    if pending is not None:
        pairs.append((pending[0], None))
    return pairs


def check_entry_points(root: Path) -> list[str]:
    """README komutlarını/portlarını pyproject ve giriş noktalarıyla karşılaştırır."""
    errors: list[str] = []
    readme = _read(root / "README.md")
    project = tomllib.loads(_read(root / "pyproject.toml")).get("project", {})
    scripts = project.get("scripts", {})

    main_source = _read(root / "src" / "main.py")
    if "DataProphetApp().run()" not in main_source:
        errors.append("src/main.py: DataProphetApp().run() çağrısı yok")
    old_init = _read(root / "src" / "old101" / "__init__.py")
    if not re.search(r"from\s+\.ui\s+import\s+main\b", old_init):
        errors.append("src/old101/__init__.py: '.ui' modülünden 'main' yeniden dışa aktarılmıyor")
    old_source = _read(root / "src" / "old101" / "ui.py")
    if "Old101App().run()" not in old_source:
        errors.append("src/old101/ui.py: Old101App().run() çağrısı yok")

    gui_source = _read(root / "src" / "gui.py")
    main_port = _port_of(gui_source, "DataProphetApp")
    old_port = _port_of(old_source, "Old101App")
    if main_port is None:
        errors.append("src/gui.py: DataProphetApp.PORT bulunamadı")
    if old_port is None:
        errors.append("src/old101/ui.py: Old101App.PORT bulunamadı")
    app_class_by_module = {"src.main": "DataProphetApp", "src.old101": "Old101App"}
    port_by_class = {"DataProphetApp": main_port, "Old101App": old_port}

    pairs = _command_port_pairs(readme.splitlines())
    for name, target in scripts.items():
        if not isinstance(target, str) or ":" not in target:
            errors.append(f"pyproject.toml: [project.scripts].{name} eksik veya geçersiz")
            continue
        module, function = target.split(":", 1)
        usage = re.compile(rf"(?<![\w-])uv\s+run\s+{re.escape(name)}(?![\w-])")
        if not usage.search(readme):
            errors.append(f"README.md: 'uv run {name}' komutu yok")
        target_file = _target_file(root, module)
        if target_file is None:
            errors.append(f"pyproject.toml: {target} modül dosyası bulunamadı")
            continue
        source = _read(target_file)
        defined = re.search(rf"def\s+{re.escape(function)}\b", source)
        reexported = re.search(rf"from\s+\S+\s+import\s+{re.escape(function)}\b", source)
        if defined is None and reexported is None:
            errors.append(f"{target_file.relative_to(root)}: '{function}' giriş noktası yok")
        app_class = app_class_by_module.get(module)
        port = port_by_class.get(app_class) if app_class else None
        if port is None:
            continue
        observed = [actual for command, actual in pairs if command == name]
        if not observed:
            errors.append(f"README.md: 'uv run {name}' yanında http://localhost:{port} yok")
        elif any(actual != port for actual in observed):
            errors.append(
                f"README.md: 'uv run {name}' yanındaki port {observed} kaynakla "
                f"uyuşmuyor (beklenen {port})"
            )
    return errors


def check_legacy_labels(root: Path) -> list[str]:
    """Tk dönemi terimlerinin tarihsel etiketle kapsandığını doğrular."""
    errors: list[str] = []
    for name in ("README.md", "todo.md"):
        lines = _read(root / name).splitlines()
        for number, line in enumerate(lines, 1):
            match = LEGACY_TERMS.search(line)
            if match and not LEGACY_LABEL.search(line):
                errors.append(
                    f"{name}:{number}: '{match.group(0)}' terimi 'eski Tk dönemi' "
                    "etiketiyle kapsanmıyor"
                )
    return errors


def main(root: Path | None = None) -> int:
    base = root if root is not None else ROOT
    errors = check_entry_points(base) + check_legacy_labels(base)
    if errors:
        print("docs_check: BAŞARISIZ", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return 1
    print("docs_check: OK (giriş noktaları/portlar, eski Tk dönemi etiketleri)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
