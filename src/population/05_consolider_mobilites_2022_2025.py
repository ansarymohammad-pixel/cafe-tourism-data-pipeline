"""CalcCAFÉ — Consolidation de SIX fichiers INSEE par année (2022–2025).

Par année, dans data/processed/mobilite/{year}/ :
  flux_mobilite_{travail,etude}_{year}.csv             (détails OD)
  mobilite_{travail,etude}_{residence,destination}_{year}.csv (totaux communaux)

Sorties dans data/processed/mobilite/consolide/ :
  mobilite_consolidee_{year}.csv                 (1 ligne / code communal)
  mobilite_consolidee_2022_2025.csv            (table multiannuelle)
  controle_consolidation_mobilite.txt          (comparaison flux / agrégats)

Les deux flux origine–destination restent dans leurs fichiers source : les
joindre aux totaux communaux multiplierait artificiellement les effectifs.
Aucun total absent n'est transformé en zéro. Les millésimes 2024/2025
ne sont valides ici qu'en tant que PROXY explicite si leur source est 2023.

Usage : python src/population/04_consolider_mobilites_2022_2025.py
        python src/population/04_consolider_mobilites_2022_2025.py --years 2022
"""
from __future__ import annotations

import argparse
import csv
import math
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INPUT = ROOT / 'data' / 'processed' / 'mobilite'
OUTPUT = INPUT / 'consolide'
YEARS = (2022, 2023, 2024, 2025)
SOURCES = {
    'workforce_residence': ('travail', 'residence'),
    'workforce_destination': ('travail', 'destination'),
    'students_residence': ('etude', 'residence'),
    'students_destination': ('etude', 'destination'),
}
HEADERS = ('geocode', 'admin_level', 'year', *SOURCES,
           'source_year', 'data_status')
ABS_TOL = 0.01


def normalize_geocode(value, *, side=None):
    """Préserver les codes INSEE comme du texte (01001 != 1001 en CSV).

    Les identifiants spéciaux (AL000, etc.) restent inchangés.
    Les codes purement numériques de 1 à 5 chiffres sont complétés à 5.
    """
    code = str(value if value is not None else '').strip().upper()
    if code in ('', 'NAN', 'NONE', '<NA>'):
        if side == 'residence':
            return 'INCONNU_RES'
        if side == 'destination':
            return 'INCONNU_DEST'
        return ''
    if code.isdigit() and 1 <= len(code) <= 5:
        return code.zfill(5)
    return code


def as_number(raw, where):
    value = str(raw or '').strip().replace(',', '.')
    if not value:
        raise ValueError(f'Nombre vide : {where}')
    try:
        n = float(value)
    except ValueError as exc:
        raise ValueError(f'Nombre incorrect {value!r} : {where}') from exc
    if not math.isfinite(n) or n < 0:
        raise ValueError(f'Effectif négatif/non fini : {where}')
    return n


def check_meta(row, year, path, lineno):
    if str(row.get('year', '')).strip() != str(year):
        raise ValueError(f'{path.name}:{lineno}: année incorrecte')
    source_year = str(row.get('source_year', '')).strip()
    status = str(row.get('data_status', '')).strip()
    if year <= 2023:
        if source_year != str(year) or status != 'OBSERVE':
            raise ValueError(f'{path.name}:{lineno}: année observée incohérente')
    else:
        if source_year != '2023' or not status.upper().startswith('PROXY'):
            raise ValueError(f'{path.name}:{lineno}: proxy 2023 non identifié')
    return source_year, status


def load_total(path, year, side):
    if not path.is_file():
        raise FileNotFoundError(f'Fichier manquant : {path}')
    out = {}
    with path.open('r', newline='', encoding='utf-8-sig') as f:
        rd = csv.DictReader(f, delimiter=';')
        required = {'geocode', 'year', 'people_estimated', 'source_year', 'data_status'}
        if not required.issubset(rd.fieldnames or []):
            raise ValueError(f'{path.name} colonnes manquantes : {required - set(rd.fieldnames or [])}')
        for lineno, row in enumerate(rd, start=2):
            code = normalize_geocode(row['geocode'], side=side)
            if not code:
                raise ValueError(f'{path.name}:{lineno}: code absent')
            if code in out:
                raise ValueError(f'{path.name}:{lineno}: doublon {code}')
            meta = check_meta(row, year, path, lineno)
            out[code] = (as_number(row['people_estimated'], f'{path.name}:{lineno}'), *meta)
    if not out:
        raise ValueError(f'Fichier vide : {path}')
    return out


def aggregate_flow(path, year, kind):
    """Lecture en flux : mémoire proportionnelle au nombre de communes, pas aux voyages."""
    if not path.is_file():
        raise FileNotFoundError(f'Fichier manquant : {path}')
    destcol = {'travail': 'DCLT', 'etude': 'DCETU'}[kind]
    residence, destination = defaultdict(float), defaultdict(float)
    count = 0
    with path.open('r', newline='', encoding='utf-8-sig') as f:
        rd = csv.DictReader(f, delimiter=';')
        required = {'CODGEO', destcol, 'flux', 'year', 'source_year', 'data_status', 'mobility_type'}
        if not required.issubset(rd.fieldnames or []):
            raise ValueError(f'{path.name}: colonnes manquantes : {required - set(rd.fieldnames or [])}')
        for lineno, row in enumerate(rd, start=2):
            check_meta(row, year, path, lineno)
            if row['mobility_type'] != kind:
                raise ValueError(f'{path.name}:{lineno}: catégorie différente de {kind}')
            a = normalize_geocode(row['CODGEO'], side='residence')
            b = normalize_geocode(row[destcol], side='destination')
            if not a or not b:
                raise ValueError(f'{path.name}:{lineno}: origine/destination vide')
            n = as_number(row['flux'], f'{path.name}:{lineno}')
            residence[a] += n
            destination[b] += n
            count += 1
    if not count:
        raise ValueError(f'Flux vide : {path}')
    return residence, destination, count


def compare(flux_totals, table_totals, what, lines):
    a, b = set(flux_totals), set(table_totals)
    if a != b:
        extra, absent = sorted(a - b), sorted(b - a)
        raise ValueError(f'{what}: communes différentes (flux uniquement : {extra[:5]}; table uniquement : {absent[:5]})')
    worst = max((abs(flux_totals[c] - table_totals[c][0]), c) for c in a)
    if worst[0] > ABS_TOL:
        raise ValueError(f'{what}: écart de {worst[0]:.6f} pour {worst[1]} (> {ABS_TOL})')
    total_f, total_t = math.fsum(flux_totals.values()), math.fsum(v[0] for v in table_totals.values())
    if abs(total_f-total_t) > ABS_TOL:
        raise ValueError(f'{what}: total flux {total_f:.4f} != total table {total_t:.4f}')
    lines.append(f'[OK] {what}: {len(a):,} communes; total {total_t:,.3f}; écart maximal {worst[0]:.6g}')


def territory_level(code):
    """Ne pas présenter les codes étrangers/spéciaux comme des communes INSEE."""
    if len(code) == 5 and code[:2] in {'2A', '2B'} and code[2:].isdigit():
        return 'COM'
    if len(code) == 5 and code.isdigit() and code[:2] not in {'00', '99'}:
        return 'COM'
    return 'EXT'  # code hors périmètre communal, conserver sans le fusionner aux résidents


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=HEADERS, delimiter=';')
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def process_year(year, base, out_dir, report):
    folder = base / str(year)
    tables = {}
    for metric, (kind, side) in SOURCES.items():
        file = folder / f'mobilite_{kind}_{side}_{year}.csv'
        tables[metric] = load_total(file, year, side)

    for kind in ('travail', 'etude'):
        file = folder / f'flux_mobilite_{kind}_{year}.csv'
        by_residence, by_dest, n = aggregate_flow(file, year, kind)
        compare(by_residence, tables[('workforce' if kind == 'travail' else 'students') + '_residence'],
                f'{year} {kind}: flux -> résidence', report)
        compare(by_dest, tables[('workforce' if kind == 'travail' else 'students') + '_destination'],
                f'{year} {kind}: flux -> destination', report)
        report.append(f'[OK] {year} {kind}: {n:,} lignes de flux origine-destination traitées')

    for label, table in tables.items():
        for unknown in ('INCONNU_RES', 'INCONNU_DEST'):
            if unknown in table:
                value = table[unknown][0]
                report.append(f'[ATTENTION] {year} {label}: {unknown} = {value:.3f}; '
                              'flux conservé hors commune connue')
                print(f'  [ATTENTION] {year} {label}: {unknown} = {value:.3f} (non attribué à une commune)')

    codes = sorted(set().union(*(set(d) for d in tables.values())))
    rows = []
    for code in codes:
        observations = [table[code] for table in tables.values() if code in table]
        meta = {(v[1], v[2]) for v in observations}
        if len(meta) != 1:
            raise ValueError(f'{year}, {code}: source_year/data_status incohérents entre indicateurs : {meta}')
        source_year, status = next(iter(meta))
        row = {'geocode': code, 'admin_level': territory_level(code), 'year': year,
               'source_year': source_year, 'data_status': status}
        for metric, table in tables.items():
            row[metric] = table[code][0] if code in table else ''  # inconnu ≠ 0
        rows.append(row)
    write_csv(out_dir / f'mobilite_consolidee_{year}.csv', rows)
    missing = {metric: len(codes) - len(table) for metric, table in tables.items()}
    n_external = sum(row['admin_level'] == 'EXT' for row in rows)
    report.append(f'[OK] {year}: {len(codes):,} codes territoriaux dont {n_external:,} hors communes (EXT); absences par indicateur : {missing}')
    print(f'[OK] {year}: {len(codes):,} codes consolidés (dont {n_external:,} EXT) ; 6 sources contrôlées')
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--years', type=int, nargs='+', choices=YEARS, default=list(YEARS))
    parser.add_argument('--input-dir', type=Path, default=INPUT)
    parser.add_argument('--output-dir', type=Path, default=OUTPUT)
    args = parser.parse_args()
    years = sorted(set(args.years))
    report = ['CalcCAFÉ — Contrôles de consolidation mobilité',
              'Données absentes laissées vides; les flux ne sont pas joints aux totaux.',
              'Comparaison de chaque total communal à la somme des flux origine-destination.', '']
    all_rows = []
    for year in years:
        all_rows.extend(process_year(year, args.input_dir, args.output_dir, report))
    combined_name = f'mobilite_consolidee_{min(years)}_{max(years)}.csv'
    write_csv(args.output_dir / combined_name, all_rows)
    report.append(f'\n[OK] Table multiannuelle : {len(all_rows):,} lignes pour {years}')
    (args.output_dir / 'controle_consolidation_mobilite.txt').write_text(
        '\n'.join(report) + '\n', encoding='utf-8')
    print(f'[OK] CSV multiannuel : {args.output_dir / combined_name}')
    print(f'[OK] Rapport : {args.output_dir / "controle_consolidation_mobilite.txt"}')


if __name__ == '__main__':
    main()
