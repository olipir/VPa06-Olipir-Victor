#!/usr/bin/env python3
"""Генератор PDF-счетов из CSV/JSON данных и HTML-шаблонов."""

from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
from pathlib import Path

import pandas as pd
from jinja2 import Environment, FileSystemLoader, select_autoescape


def _configure_weasyprint_dll_paths() -> None:
    """Подключает Pango/GTK DLL на Windows (MSYS2) и macOS (Homebrew)."""
    if os.environ.get("WEASYPRINT_DLL_DIRECTORIES"):
        return

    candidates: list[Path] = []
    if platform.system() == "Windows":
        candidates = [
            Path(r"C:\msys64\ucrt64\bin"),
            Path(r"C:\msys64\mingw64\bin"),
            Path(r"C:\Program Files\GTK3-Runtime Win64\bin"),
        ]
    elif platform.system() == "Darwin":
        candidates = [
            Path("/opt/homebrew/lib"),
            Path("/usr/local/lib"),
        ]

    existing = [str(p) for p in candidates if p.is_dir()]
    if existing:
        os.environ["WEASYPRINT_DLL_DIRECTORIES"] = os.pathsep.join(existing)


_configure_weasyprint_dll_paths()

try:
    from weasyprint import HTML
except OSError as exc:
    print(
        "\nОшибка: не удалось загрузить WeasyPrint.\n"
        "Windows: установите MSYS2 и выполните "
        "'pacman -S mingw-w64-ucrt-x86_64-pango',\n"
        "либо задайте WEASYPRINT_DLL_DIRECTORIES.\n"
        "macOS: brew install pango\n"
        f"Подробности: {exc}\n"
    )
    sys.exit(1)

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
TEMPLATES_DIR = BASE_DIR / "templates"
OUTPUT_DIR = BASE_DIR / "output"
FONTS_DIR = BASE_DIR / "fonts"

FONT_CANDIDATES = [
    "DejaVuSans.ttf",
    "Roboto-Regular.ttf",
    "dejavu-sans/DejaVuSans.ttf",
]


def print_header(title: str) -> None:
    width = 50
    print()
    print("=" * width)
    print(f"  {title}")
    print("=" * width)


def print_menu(title: str, items: list[str]) -> None:
    print_header(title)
    if not items:
        print("  (нет доступных вариантов)")
        return
    for i, name in enumerate(items, start=1):
        print(f"  {i}. {name}")
    print()


def choose_index(prompt: str, count: int) -> int:
    if count == 0:
        raise SystemExit("Нет доступных вариантов для выбора.")

    while True:
        raw = input(f"{prompt} (1–{count}): ").strip()
        if not raw.isdigit():
            print("  Введите номер из списка.")
            continue
        index = int(raw)
        if 1 <= index <= count:
            return index - 1
        print(f"  Номер должен быть от 1 до {count}.")


def find_font() -> Path:
    for name in FONT_CANDIDATES:
        path = FONTS_DIR / name
        if path.is_file():
            return path.resolve()

    system_paths: list[Path] = []
    if platform.system() == "Windows":
        windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
        system_paths = [
            windir / "Fonts" / "DejaVuSans.ttf",
            windir / "Fonts" / "arial.ttf",
        ]
    elif platform.system() == "Darwin":
        system_paths = [
            Path("/Library/Fonts/DejaVuSans.ttf"),
            Path("/System/Library/Fonts/Supplemental/Arial Unicode.ttf"),
            Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
        ]

    for path in system_paths:
        if path.is_file():
            return path.resolve()

    raise FileNotFoundError(
        "Шрифт с поддержкой кириллицы не найден.\n"
        f"Поместите DejaVuSans.ttf в папку: {FONTS_DIR}"
    )


def list_data_files() -> list[Path]:
    files: list[Path] = []
    if DATA_DIR.is_dir():
        for ext in ("*.csv", "*.json"):
            files.extend(sorted(DATA_DIR.glob(ext)))
    return files


def list_templates() -> list[Path]:
    if not TEMPLATES_DIR.is_dir():
        return []
    return sorted(TEMPLATES_DIR.glob("*.html"))


def load_invoices_from_csv(path: Path) -> dict[str, dict]:
    df = pd.read_csv(path, encoding="utf-8")
    required = {
        "invoice_id", "date", "customer_name", "customer_address",
        "item_name", "quantity", "unit_price", "total",
    }
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"В CSV отсутствуют столбцы: {', '.join(sorted(missing))}")

    invoices: dict[str, dict] = {}
    grouped = df.groupby("invoice_id", sort=False)

    for invoice_id, group in grouped:
        first = group.iloc[0]
        items = []
        for _, row in group.iterrows():
            items.append({
                "name": str(row["item_name"]),
                "quantity": int(row["quantity"]),
                "unit_price": float(row["unit_price"]),
                "total": float(row["total"]),
            })
        invoices[str(invoice_id)] = {
            "invoice_id": str(invoice_id),
            "date": str(first["date"]),
            "customer_name": str(first["customer_name"]),
            "customer_address": str(first["customer_address"]),
            "items": items,
            "total": sum(item["total"] for item in items),
        }
    return invoices


def load_invoices_from_json(path: Path) -> dict[str, dict]:
    with path.open(encoding="utf-8") as f:
        data = json.load(f)

    if isinstance(data, dict):
        records = data.get("invoices", [data])
    elif isinstance(data, list):
        records = data
    else:
        raise ValueError("JSON должен содержать объект или массив счетов.")

    invoices: dict[str, dict] = {}
    for record in records:
        invoice_id = str(record["invoice_id"])
        items = []
        for item in record["items"]:
            items.append({
                "name": str(item.get("name", item.get("item_name", ""))),
                "quantity": int(item["quantity"]),
                "unit_price": float(item["unit_price"]),
                "total": float(item["total"]),
            })
        invoices[invoice_id] = {
            "invoice_id": invoice_id,
            "date": str(record["date"]),
            "customer_name": str(record["customer_name"]),
            "customer_address": str(record["customer_address"]),
            "items": items,
            "total": sum(i["total"] for i in items),
        }
    return invoices


def load_invoices(path: Path) -> dict[str, dict]:
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return load_invoices_from_csv(path)
    if suffix == ".json":
        return load_invoices_from_json(path)
    raise ValueError(f"Неподдерживаемый формат: {suffix}")


def render_template(template_path: Path, context: dict) -> str:
    env = Environment(
        loader=FileSystemLoader(template_path.parent),
        autoescape=select_autoescape(["html"]),
    )
    template = env.get_template(template_path.name)
    return template.render(**context)


def generate_pdf(html_content: str, output_path: Path, base_url: str) -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    HTML(string=html_content, base_url=base_url).write_pdf(output_path)


def open_pdf(path: Path) -> None:
    system = platform.system()
    try:
        if system == "Windows":
            os.startfile(str(path))
        elif system == "Darwin":
            subprocess.run(["open", str(path)], check=True)
        else:
            subprocess.run(["xdg-open", str(path)], check=True)
    except Exception as exc:
        print(f"  Не удалось открыть PDF автоматически: {exc}")
        print(f"  Файл сохранён: {path}")


def main() -> None:
    print_header("Генератор PDF-счетов")

    data_files = list_data_files()
    templates = list_templates()

    print_menu("Файлы с данными", [f.name for f in data_files])
    print_menu("HTML-шаблоны", [f.name for f in templates])

    if not data_files:
        raise SystemExit(f"Положите CSV или JSON файлы в: {DATA_DIR}")
    if not templates:
        raise SystemExit(f"Положите HTML-шаблоны в: {TEMPLATES_DIR}")

    data_idx = choose_index("Выберите файл данных", len(data_files))
    template_idx = choose_index("Выберите HTML-шаблон", len(templates))

    data_path = data_files[data_idx]
    template_path = templates[template_idx]

    print(f"\n  Файл данных: {data_path.name}")
    print(f"  Шаблон:      {template_path.name}")

    invoices = load_invoices(data_path)
    invoice_ids = sorted(invoices.keys())

    print_menu("Доступные счета (invoice id)", invoice_ids)
    invoice_idx = choose_index("Выберите счёт", len(invoice_ids))
    invoice_id = invoice_ids[invoice_idx]
    invoice = invoices[invoice_id]

    font_path = find_font()
    context = {**invoice, "font_path": font_path.as_uri()}

    print(f"\n  Генерация PDF для счёта {invoice_id}...")
    html_content = render_template(template_path, context)

    safe_id = invoice_id.replace("/", "-").replace("\\", "-")
    output_path = OUTPUT_DIR / f"{safe_id}.pdf"

    generate_pdf(html_content, output_path, base_url=template_path.parent.as_uri())
    print(f"  PDF сохранён: {output_path}")

    open_pdf(output_path)
    print("  PDF открыт в системной программе.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n  Отменено пользователем.")
        sys.exit(0)
