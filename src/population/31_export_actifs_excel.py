"""CalcCAFÉ — Export lisible des actifs occupés 2022–2025.

Installation locale (une seule fois) : python -m pip install openpyxl
Exécution : python src/population/31_export_actifs_excel.py

Ne modifie jamais le CSV source. Les communes restent dans le CSV ;
le classeur contient les départements et régions, un guide et des contrôles.
"""

from __future__ import annotations

import argparse
import csv
from collections import Counter
from pathlib import Path

try:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.table import Table, TableStyleInfo
except ImportError as exc:
    raise SystemExit(
        "Dépendance manquante : exécute python -m pip install openpyxl "
        "dans le terminal de ton projet, puis relance ce script."
    ) from exc

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_INPUT = ROOT / "data/processed/population/actifs_occ_2022_2025.csv"
DEFAULT_OUTPUT = ROOT / "data/final/population/CalcCAFE_ACTIFS_2022_2025_SYNTHESE.xlsx"
YEARS = (2022, 2023, 2024, 2025)
LEVELS = ("COM", "DEP", "REG")
HEADER = (
    "Code INSEE", "Niveau", "Année", "Tranche d'âge", "Sexe",
    "Actifs occupés résidents", "Année source", "Statut",
)
COLOR = "184E77"


def decorate(ws, widths, tablename=None):
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    ws.sheet_view.showGridLines = False
    ws.row_dimensions[1].height = 25
    for cell in ws[1]:
        cell.fill = PatternFill("solid", fgColor=COLOR)
        cell.font = Font(name="Aptos", color="FFFFFF", bold=True)
        cell.alignment = Alignment(vertical="center")
    for col, width in widths.items():
        ws.column_dimensions[col].width = width
    if tablename and ws.max_row >= 2:
        t = Table(displayName=tablename, ref=f"A1:H{ws.max_row}")
        t.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True)
        ws.add_table(t)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    p.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = p.parse_args()

    if not args.input.is_file():
        raise SystemExit(f"CSV introuvable : {args.input}")
    args.output.parent.mkdir(parents=True, exist_ok=True)

    wb = Workbook()
    guide = wb.active
    guide.title = "GUIDE"
    details = [
        ("CALCCAFÉ | ACTIFS OCCUPÉS 2022–2025", ""),
        ("Source", "actifs_occ_2022_2025.csv"),
        ("Périmètre Excel", "Départements (DEP) et régions (REG)"),
        ("Communes", "Disponibles dans le CSV complet ; non dupliquées ici"),
        ("2022", "ACT1 2022 observé ; valeurs manquantes signalées"),
        ("2023", "MELODI ACT1 2023 observé"),
        ("2024 et 2025", "Copie de 2023 : PROXY_2023_NON_OBSERVE"),
        ("Indicateur", "Actifs occupés au lieu de résidence, par âge et sexe"),
        ("Valeurs vides", "Non renseignées, ne pas transformer en zéro"),
        ("Important", "COM, DEP, REG sont des vues distinctes ; ne pas les additionner"),
        ("Codes INSEE", "Conservés comme texte, y compris les zéros initiaux"),
    ]
    for line in details:
        guide.append(line)
    guide.sheet_view.showGridLines = False
    guide.column_dimensions["A"].width = 38
    guide.column_dimensions["B"].width = 83
    guide.row_dimensions[1].height = 29
    for cell in guide[1]:
        cell.fill = PatternFill("solid", fgColor=COLOR)
        cell.font = Font(name="Aptos", color="FFFFFF", bold=True)
    for row in guide.iter_rows(min_row=2, max_col=2):
        row[0].font = Font(name="Aptos", bold=True, color=COLOR)
        row[1].alignment = Alignment(wrap_text=True)

    annual = {}
    for year in YEARS:
        sheet = wb.create_sheet(f"{year}_DEP_REG")
        sheet.append(HEADER)
        annual[year] = sheet

    counts = Counter()
    missing = Counter()
    statuses = Counter()
    with args.input.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh, delimiter=";")
        required = {"geocode", "admin_level", "year", "age_group", "sex",
                    "workforce_residence", "source_year", "data_status"}
        if not required.issubset(reader.fieldnames or []):
            raise SystemExit(f"Colonnes CSV manquantes : {required - set(reader.fieldnames or [])}")
        for number, item in enumerate(reader, 2):
            try:
                year = int(item["year"])
                source_year = int(item["source_year"])
            except ValueError as exc:
                raise SystemExit(f"Année non valide à la ligne {number}") from exc
            level = item["admin_level"].strip()
            if year not in YEARS or level not in LEVELS:
                continue
            counts[(year, level)] += 1
            status = item["data_status"].strip()
            statuses[(year, status)] += 1
            raw = item["workforce_residence"].strip()
            if not raw:
                missing[(year, level)] += 1
            if level not in ("DEP", "REG"):
                continue
            val = float(raw.replace(",", ".")) if raw else None
            ws = annual[year]
            ws.append((item["geocode"].strip(), level, year,
                       item["age_group"], item["sex"], val, source_year, status))
            ws.cell(ws.max_row, 1).number_format = "@"
            if val is not None:
                ws.cell(ws.max_row, 6).number_format = "#,##0.00"

    for year, sheet in annual.items():
        decorate(sheet, {"A": 16, "B": 13, "C": 13, "D": 22,
                         "E": 15, "F": 28, "G": 18, "H": 32}, f"Actifs{year}")

    control = wb.create_sheet("CONTROLES")
    control.append(("Année", "Niveau", "Lignes CSV", "Valeurs manquantes", "Remarque"))
    for year in YEARS:
        for level in LEVELS:
            count_missing = missing[(year, level)]
            control.append((year, level, counts[(year, level)], count_missing,
                            "Incomplet" if count_missing else ""))
    decorate(control, {"A": 13, "B": 15, "C": 20, "D": 24, "E": 26})
    wb.save(args.output)
    print(f"[OK] Classeur Excel créé : {args.output}")
    print(f"[INFO] Observations manquantes : {sum(missing.values())}")
    print("[INFO] Les communes restent dans le CSV source.")


if __name__ == "__main__":
    main()
