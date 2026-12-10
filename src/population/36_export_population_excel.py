"""CalcCAFE — presentation Excel (openpyxl, sans artifact_tool).

Depuis la racine du projet cafe :
  python -m pip install openpyxl
  python src/population/36_export_population_excel.py --level DEP --max-rows 10000
  python src/population/36_export_population_excel.py --geocode 01009

Les fichiers CSV originaux ne sont jamais modifies. Par defaut, au maximum 2000
lignes par annee sont exportees ; --max-rows 0 exporte toutes les lignes filtrees,
avec un maximum de 1 048 575 lignes de donnees par feuille Excel.
"""
from __future__ import annotations

import argparse
import csv
from collections import Counter
from pathlib import Path

from openpyxl import Workbook
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_INPUT = ROOT / "data/final/population/CAFE_POPULATION_2022_2025.csv"
DEFAULT_OUTPUT = ROOT / "data/final/population/CAFE_POPULATION_PRESENTATION.xlsx"
YEARS = (2022, 2023, 2024, 2025)
KEYS = ("geocode", "admin_level", "year", "age_group", "sex")
METRICS = ("residents", "workforce", "students", "retirees")
STATUSES = ("residents_data_status", "workforce_data_status", "students_data_status", "retirees_status")
HEADERS = ("Code INSEE", "Niveau", "Année", "Âge", "Sexe", "Résidents", "Actifs occupés", "Étudiants (estim.)", "Retraités (estim.)")
BLUE = "14385A"
PALE_BLUE = "E8F0F7"
STATUS_COLORS = {"OBSERVÉ": "DDF5E8", "PROXY": "FFF0C9", "ESTIMÉ NON VALIDÉ": "FFE0D9", "NON DISPONIBLE": "EBEFF4", "À VÉRIFIER": "F2E6FF"}
MAX_EXCEL_DATA_ROWS = 1_048_575


def compact_status(raw: str, value: float | None) -> str:
    if value is None:
        return "NON DISPONIBLE"
    code = (raw or "").strip().upper()
    if "NON_VALIDE" in code or "ESTIM" in code:
        return "ESTIMÉ NON VALIDÉ"
    if "PROXY" in code or "NON_OBSERV" in code:
        return "PROXY"
    if code.startswith("OBSERV"):
        return "OBSERVÉ"
    return "À VÉRIFIER"  # pas d'observation inferee en absence de statut


def number_or_none(value: str | None) -> float | None:
    if value is None or not value.strip():
        return None
    try:
        return float(value.replace("\u00a0", "").replace(" ", "").replace(",", "."))
    except ValueError:
        raise ValueError(f"Valeur numerique invalide dans CSV : {value!r}")


def style_sheet(ws, headers):
    ws.append(list(headers))
    ws.sheet_view.showGridLines = False
    ws.freeze_panes = "F2"
    ws.row_dimensions[1].height = 30
    for col, cell in enumerate(ws[1], start=1):
        cell.fill = PatternFill("solid", fgColor=BLUE)
        cell.font = Font(name="Aptos", color="FFFFFF", bold=True, size=11)
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(col)].width = (16 if col <= 3 else 20)
    ws.column_dimensions["D"].width = 22
    ws.column_dimensions["E"].width = 12
    for col in "FGHI":
        ws.column_dimensions[col].width = 24


def setup_summary(ws, args):
    ws.title = "LIRE_AVANT"
    ws.sheet_view.showGridLines = False
    ws.merge_cells("A1:D1")
    cell = ws["A1"]
    cell.value = "CalcCAFÉ | POPULATION 2022–2025"
    cell.font = Font(name="Aptos Display", size=17, bold=True, color="FFFFFF")
    cell.fill = PatternFill("solid", fgColor=BLUE)
    cell.alignment = Alignment(vertical="center")
    ws.row_dimensions[1].height = 42
    content = [
        ("INDICATEUR", "DÉFINITION"),
        ("Résidents", "Effectifs de population par territoire, âge et sexe."),
        ("Actifs occupés", "Actifs au lieu de résidence, et non emplois sur place."),
        ("Étudiants", "Répartition par âge et sexe estimée, non validée."),
        ("Retraités", "Assimilés aux résidents seniors : hypothèse non validée."),
        ("", ""),
        ("STATUT", "SIGNIFICATION"),
        ("OBSERVÉ", "Effectif provenant de la source du millésime indiqué."),
        ("PROXY", "Report depuis un autre millésime : pas une observation de l'année cible."),
        ("ESTIMÉ NON VALIDÉ", "Calcul ou ventilation hypothétique non validé."),
        ("NON DISPONIBLE", "Valeur absente ; ne pas interpréter comme zéro."),
        ("À VÉRIFIER", "La valeur existe, mais sa provenance n'a pas été identifiée."),
        ("", ""),
        ("RÈGLES", "Ne pas additionner résidents, actifs, étudiants et retraités."),
        ("", "Ne pas additionner COM, DEP, REG entre eux."),
        ("", "Le CSV est exhaustif ; ce classeur est une vue de présentation."),
        ("", "Les codes INSEE sont conservés comme texte (zéros initiaux)."),
        ("", "Ne jamais transformer les données absentes en zéro."),
    ]
    for r, (key, val) in enumerate(content, start=3):
        ws.cell(r, 1, key)
        ws.cell(r, 2, val)
        if key in ("INDICATEUR", "STATUT", "RÈGLES"):
            for column in (1, 2):
                c = ws.cell(r, column)
                c.fill = PatternFill("solid", fgColor=PALE_BLUE)
                c.font = Font(bold=True, color=BLUE)
        if key in STATUS_COLORS:
            ws.cell(r, 1).fill = PatternFill("solid", fgColor=STATUS_COLORS[key])
    ws["A23"] = "ANNÉE"
    ws["B23"] = "LIGNES EXPORTÉES"
    for cell in ws[23][:2]:
        cell.fill = PatternFill("solid", fgColor=BLUE)
        cell.font = Font(bold=True, color="FFFFFF")
    ws["A30"] = "CSV source"
    ws["B30"] = str(args.input)
    ws["A31"] = "Sélection"
    ws["B31"] = f"Niveau={args.level or 'tous'} ; code={args.geocode or 'tous'} ; max/année={args.max_rows or 'tous'}"
    ws.column_dimensions["A"].width = 30
    ws.column_dimensions["B"].width = 95


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    ap.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    ap.add_argument("--level", choices=["COM", "DEP", "REG"])
    ap.add_argument("--geocode")
    ap.add_argument("--year", type=int, choices=YEARS)
    ap.add_argument("--max-rows", type=int, default=2000, help="Lignes max par année ; 0 = toutes (dans la limite Excel)")
    args = ap.parse_args()
    if args.max_rows < 0:
        ap.error("--max-rows doit etre >= 0")
    if not args.input.is_file():
        ap.error(f"CSV introuvable : {args.input}")
    years = (args.year,) if args.year else YEARS
    wb = Workbook()
    summary = wb.active
    setup_summary(summary, args)
    sheets = {}
    counts = Counter({y: 0 for y in years})
    for year in years:
        data = wb.create_sheet(str(year))
        qa = wb.create_sheet(f"QUALITE_{year}")
        style_sheet(data, HEADERS)
        style_sheet(qa, ("Code INSEE", "Niveau", "Année", "Âge", "Sexe", "Résidents", "Actifs", "Étudiants", "Retraités"))
        sheets[year] = (data, qa)

    with args.input.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter=";")
        missing = set(KEYS + METRICS) - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"Colonnes CSV requises absentes : {sorted(missing)}")
        for row in reader:
            year = int(float(row["year"]))
            if year not in sheets:
                continue
            level = row["admin_level"].strip().upper()
            if args.level and level != args.level:
                continue
            code = row["geocode"].strip().upper()
            if args.geocode and code.zfill(5) != args.geocode.strip().upper().zfill(5):
                continue
            if args.max_rows and counts[year] >= args.max_rows:
                continue
            if counts[year] >= MAX_EXCEL_DATA_ROWS:
                raise ValueError(f"Feuille {year} : limite Excel atteinte. Utiliser --level, --geocode ou --max-rows.")
            values = [number_or_none(row[key]) for key in METRICS]
            keys = [code, level, year, row["age_group"], row["sex"]]
            data, qa = sheets[year]
            data.append(keys + values)
            qa.append(keys + [compact_status(row.get(key, ""), v) for key, v in zip(STATUSES, values)])
            data.cell(data.max_row, 1).number_format = "@"
            qa.cell(qa.max_row, 1).number_format = "@"
            for col in range(6, 10):
                data.cell(data.max_row, col).number_format = '#,##0.00;[Red](#,##0.00);–'
            counts[year] += 1
    for year in years:
        data, qa = sheets[year]
        if counts[year]:
            for ws in (data, qa):
                ws.auto_filter.ref = f"A1:I{counts[year] + 1}"
            # Excel affiche les statuts en couleur sans enregistrer une couleur par cellule.
            for col in "FGHI":
                for status, color in STATUS_COLORS.items():
                    qa.conditional_formatting.add(
                        f"{col}2:{col}{counts[year]+1}",
                        CellIsRule(operator="equal", formula=[f'"{status}"'],
                                   fill=PatternFill("solid", fgColor=color))
                    )
        summary.cell(24 + years.index(year), 1, year)
        summary.cell(24 + years.index(year), 2, counts[year])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    wb.save(args.output)
    print(f"[OK] Export Excel : {args.output}")
    for y in years:
        print(f"[LIGNES] {y}: {counts[y]:,}")
    print("[NOTE] Le CSV source reste intact et exhaustif.")


if __name__ == "__main__":
    main()
