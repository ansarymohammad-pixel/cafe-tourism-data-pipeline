"""CalcCAFÉ — rassembler les CSV des résidents dans un seul classeur Excel.

Entrées :
    data/processed/population/2022/residents_2022.csv
    data/processed/population/2023/residents_2023.csv
    data/processed/population/2024/residents_2024.csv
    data/processed/population/2025/residents_2025.csv

Sortie : data/final/population/CalcCAFE_RESIDENTS_2022_2025.xlsx

Chaque année est dans son propre onglet. Cela évite de dépasser
la limite Excel d'environ 1,05 million de lignes par feuille.
Les années 2024/2025 restent explicitement identifiées comme PROXY
dans les colonnes source_year et data_status.
"""
from __future__ import annotations

import argparse
import csv
import math
from pathlib import Path

import xlsxwriter

ROOT = Path(__file__).resolve().parents[2]
INPUT_DIR = ROOT / "data" / "processed" / "population"
DEFAULT_OUTPUT = ROOT / "data" / "final" / "population" / "CalcCAFE_RESIDENTS_2022_2025.xlsx"
YEARS = (2022, 2023, 2024, 2025)
COLUMNS = (
    "geocode", "admin_level", "year", "age_group", "sex",
    "residents", "source_year", "data_status",
)
LEVELS = {"COM", "DEP", "REG"}
EXCEL_MAX_ROWS = 1_048_576


def load_and_write_sheet(workbook, year: int, path: Path) -> tuple[int, int]:
    """Copier le CSV dans un onglet, en contrôlant les clés et les types."""
    if not path.is_file():
        raise FileNotFoundError(
            f"CSV introuvable pour {year} : {path}\n"
            "Exécute d'abord le script 01_residents_CalcCAFE_2022_2025_melt.py."
        )

    ws = workbook.add_worksheet(str(year))
    ws.set_tab_color("#2563EB" if year <= 2023 else "#D97706")
    ws.freeze_panes(1, 2)
    ws.set_column("A:A", 15)
    ws.set_column("B:B", 15)
    ws.set_column("C:C", 10)
    ws.set_column("D:D", 20)
    ws.set_column("E:E", 10)
    ws.set_column("F:F", 19)
    ws.set_column("G:G", 15)
    ws.set_column("H:H", 25)

    header_fmt = workbook.add_format({
        "bold": True, "bg_color": "#16324F", "font_color": "#FFFFFF",
        "border": 1, "border_color": "#DCE4EE", "text_wrap": True,
        "valign": "vcenter",
    })
    text_fmt = workbook.add_format({"num_format": "@"})
    number_fmt = workbook.add_format({"num_format": "#,##0.00"})
    proxy_fmt = workbook.add_format({
        "num_format": "@", "font_color": "#92400E", "bg_color": "#FFF3D6"
    })

    ws.set_row(0, 30)
    for col, name in enumerate(COLUMNS):
        ws.write_string(0, col, name, header_fmt)

    total = 0
    empty = 0
    seen = set()
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        # Les fichiers produits par le script précédent sont séparés par ';'.
        reader = csv.DictReader(stream, delimiter=";")
        found = set(reader.fieldnames or [])
        missing = set(COLUMNS) - found
        if missing:
            raise ValueError(f"{path.name} : colonnes manquantes : {sorted(missing)}")

        for row in reader:
            total += 1
            if total >= EXCEL_MAX_ROWS:
                raise ValueError(
                    f"{path.name} dépasse la limite Excel par onglet "
                    f"({EXCEL_MAX_ROWS - 1} lignes de données)."
                )
            code = (row["geocode"] or "").strip().upper()
            level = (row["admin_level"] or "").strip().upper()
            age = (row["age_group"] or "").strip()
            sex = (row["sex"] or "").strip().upper()
            status = (row["data_status"] or "").strip()
            if not code or level not in LEVELS:
                raise ValueError(f"{path.name}, ligne {total+1} : géographie invalide")
            if row["year"] != str(year):
                raise ValueError(f"{path.name}, ligne {total+1} : année incorrecte")
            if age not in {"toddler", "kid", "teenager", "young_adults", "adults", "seniors"}:
                raise ValueError(f"{path.name}, ligne {total+1} : âge invalide")
            if sex not in {"M", "F"}:
                raise ValueError(f"{path.name}, ligne {total+1} : sexe invalide")
            source_year = (row["source_year"] or "").strip()
            if source_year not in {"2022", "2023"}:
                raise ValueError(f"{path.name}, ligne {total+1} : source_year incorrect")
            if year >= 2024 and (source_year != "2023" or not status.startswith("PROXY")):
                raise ValueError(f"{path.name}, ligne {total+1} : proxy non identifié")
            if year <= 2023 and (source_year != str(year) or status != "OBSERVE"):
                raise ValueError(f"{path.name}, ligne {total+1} : observation incohérente")

            key = (code, level, age, sex)
            if key in seen:
                raise ValueError(f"{path.name} : doublon {key}")
            seen.add(key)

            target = total  # ligne Excel 0 = en-tête
            for c, value in (
                (0, code), (1, level), (3, age), (4, sex),
            ):
                ws.write_string(target, c, value, text_fmt)
            ws.write_number(target, 2, year)
            ws.write_number(target, 6, int(source_year))
            ws.write_string(target, 7, status, proxy_fmt if status.startswith("PROXY") else text_fmt)

            raw = (row["residents"] or "").strip()
            if raw.lower() in {"", "nan", "none", "null", "<na>"}:
                empty += 1
                ws.write_blank(target, 5, None)
            else:
                try:
                    number = float(raw.replace(",", "."))
                except ValueError as exc:
                    raise ValueError(f"{path.name}, ligne {total+1} : nombre invalide {raw!r}") from exc
                if not math.isfinite(number) or number < 0:
                    raise ValueError(f"{path.name}, ligne {total+1} : effectif invalide")
                ws.write_number(target, 5, number, number_fmt)

    if total == 0:
        raise ValueError(f"{path.name} est vide")
    ws.autofilter(0, 0, total, len(COLUMNS) - 1)
    print(f"  [OK] {year} : {total:,} lignes ; {empty:,} effectifs manquants", flush=True)
    return total, empty


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=INPUT_DIR)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--years", nargs="+", type=int, choices=YEARS, default=list(YEARS))
    args = parser.parse_args()
    years = sorted(set(args.years))

    paths = {year: args.input_dir / str(year) / f"residents_{year}.csv" for year in years}
    unavailable = [str(path) for path in paths.values() if not path.is_file()]
    if unavailable:
        raise SystemExit("Fichiers introuvables :\n" + "\n".join(unavailable))

    args.output.parent.mkdir(parents=True, exist_ok=True)
    print("=== Assemblage CalcCAFÉ — Résidents ===", flush=True)
    try:
        with xlsxwriter.Workbook(str(args.output), {"constant_memory": True}) as wb:
            for year in years:
                load_and_write_sheet(wb, year, paths[year])
    except Exception:
        # Ne pas laisser un classeur partiel après une erreur.
        if args.output.exists():
            args.output.unlink()
        raise
    print(f"\n[OK] Classeur créé : {args.output}")
    print("Onglets :", ", ".join(map(str, years)))


if __name__ == "__main__":
    main()
