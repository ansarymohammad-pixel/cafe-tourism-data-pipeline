"""CalcCAFE tourisme 2022-2025 : pipeline et audit.

python src/tourisme/run_all.py                   # 09, 13..54 et audit
python src/tourisme/run_all.py --skip-09         # données brutes déjà présentes
python src/tourisme/run_all.py --finalize        # 52 et 54, puis audit
python src/tourisme/run_all.py --verify-only     # fichiers attendus et audit
python src/tourisme/run_all.py --audit-only      # audit seulement
python src/tourisme/run_all.py --only-stage 53
python src/tourisme/run_all.py --from-stage 51

Les classeurs attendus ont quatre onglets : MARCHAND, NON_MARCHAND, CONTROLES et CONTROLES_GEO.

Le script 09 (téléchargements potentiellement lourds) est détecté dans
src/tourisme ; aucun format de sortie non vérifié ne lui est attribué.
"""
from __future__ import annotations
import argparse
import csv
import subprocess
import sys
import time
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOURISME = ROOT / 'src/tourisme'
RAW = ROOT / 'data/raw/tourisme'
PROCESSED = ROOT / 'data/processed/tourisme'
FINAL = ROOT / 'data/final/tourisme'
YEARS = (2022, 2023, 2024, 2025)
STAGES = (
    ('09', None, None),
    ('13', 'download/13_nuitees_2022_2025.py', 'nuites_{year}.csv'),
    ('18', 'distribution_com/18_capacites_communales.py', 'capacites_communales_{year}.csv'),
    ('20', 'distribution_com/20_estimation_nuitees_communales.py', 'nuites_communales_estimees_{year}.csv'),
    ('46', 'distribution_com/46_nonmarche.py', 'nuites_non_marchandes_{year}.csv'),
    ('47', 'distribution_com/47_logements_2022.py', 'residences_secondaires_occasionnelles_{year}_communes.csv'),
    ('49', 'distribution_com/49_integration_non_marchand.py', 'cles_repartition_non_marchand_{year}.csv'),
    ('50', 'distribution_com/50_non_marchand_com_dep_reg.py', 'cles_non_marchandes_com_dep_reg_{year}.csv'),
    ('51', 'distribution_com/51_tourisme_marchand_2022.py', 'tourisme_marchand_com_dep_reg_{year}.csv'),
    ('52', 'distribution_com/52_scenario_non_marchand_2022_2025.py', 'scenario_non_marchand_com_dep_reg_{year}.csv'),
    ('53', 'distribution_com/53_ventilation_mensuelle_2022.py', 'tourisme_marchand_mensuel_com_dep_reg_{year}.csv'),
    ('54', '54_assembler_cafe_2022_2025.py', None),
)
CATEGORIES = {
    'MARCHAND': ('hotel_nights', 'camping_nights', 'other_nights'),
    'NON_MARCHAND': ('family_nights', 'secondary_residence'),
}
MONTHS = 'january february march april may june july august september october november december'.split()


def args_parse():
    p = argparse.ArgumentParser(description=__doc__)
    modes = p.add_mutually_exclusive_group()
    modes.add_argument('--finalize', action='store_true')
    modes.add_argument('--only-stage', choices=[s[0] for s in STAGES])
    modes.add_argument('--from-stage', choices=[s[0] for s in STAGES])
    modes.add_argument('--verify-only', action='store_true')
    modes.add_argument('--audit-only', action='store_true')
    p.add_argument('--skip-09', action='store_true', help='Ne pas relancer les téléchargements lourds')
    p.add_argument('--verbose', action='store_true')
    p.add_argument('--strict-audit', action='store_true', help='Code erreur si écarts ou contrôles indéterminés')
    return p.parse_args()


def select_stages(a):
    if a.finalize:
        return [s for s in STAGES if s[0] in ('52', '54')]
    if a.only_stage:
        return [s for s in STAGES if s[0] == a.only_stage]
    if a.from_stage:
        index = next(i for i, s in enumerate(STAGES) if s[0] == a.from_stage)
        return list(STAGES[index:])
    return list(STAGES[1:] if (a.skip_09 or a.verify_only or a.audit_only) else STAGES)


def script_path(stage):
    if stage[0] != '09':
        path = TOURISME / stage[1]
        if not path.is_file():
            raise FileNotFoundError(f'Script absent : {path}')
        return path
    matches = sorted(TOURISME.rglob('09_tourisme_extraction.py'))
    if not matches:
        matches = sorted(TOURISME.rglob('09_*.py'))
    if len(matches) != 1:
        raise FileNotFoundError(
            f'Script 09 introuvable ou ambigu ({len(matches)} fichiers). '
            'Vérifier son emplacement ou utiliser --skip-09.'
        )
    return matches[0]


def outputs(stage):
    ident, _, template = stage
    if ident == '09':
        return []  # Contrat de sortie 09 inconnu
    if ident == '54':
        return [p for y in YEARS for p in (
            FINAL / f'CAFE_TOURISME_{y}.xlsx',
            FINAL / str(y) / f'CAFE_TOURISME_{y}_MARCHAND_V2.csv',
            FINAL / str(y) / f'CAFE_TOURISME_{y}_NON_MARCHAND_V2.csv')]
    return [PROCESSED / str(y) / template.format(year=y) for y in YEARS]


def check_outputs(stage):
    missing = [p for p in outputs(stage) if not p.is_file() or p.stat().st_size == 0]
    if missing:
        raise FileNotFoundError(f'Sorties {stage[0]} absentes/vides :\n' + '\n'.join(map(str, missing)))
    if stage[0] == '54':
        ns = {'x': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
        for year in YEARS:
            book = FINAL / f'CAFE_TOURISME_{year}.xlsx'
            with zipfile.ZipFile(book) as z:
                root = ET.fromstring(z.read('xl/workbook.xml'))
            names = {node.attrib['name'] for node in root.findall('.//x:sheet', ns)}
            if not {'MARCHAND', 'NON_MARCHAND', 'CONTROLES', 'CONTROLES_GEO'}.issubset(names):
                raise ValueError(f'{book.name}: onglets manquants, trouvés : {sorted(names)}')
    return len(outputs(stage))


def check_raw(stages):
    ids = {s[0] for s in stages}
    expected = {}
    if ids & {'13', '53', '54'}:
        expected['fréquentation'] = RAW / 'frequentation_brut.csv'
    if ids & {'46', '52'}:
        expected['tourisme national'] = RAW / 'tourisme_national_brut.csv'
    if '18' in ids:
        expected.update({f'capacités {y}': RAW / f'capacites_{y}.csv' for y in YEARS})
    absent = [f'{name} : {path}' for name, path in expected.items() if not path.is_file()]
    if absent:
        raise FileNotFoundError('Sources manquantes :\n' + '\n'.join(absent))


def run_stage(stage, verbose):
    path = script_path(stage)
    start = time.perf_counter()
    print(f'[{stage[0]}] {path.name}', flush=True)
    command = [sys.executable, str(path)]
    if verbose:
        subprocess.run(command, cwd=ROOT, check=True)
    else:
        result = subprocess.run(command, cwd=ROOT, text=True, errors='replace',
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if result.returncode:
            print(result.stdout, file=sys.stderr)
            raise RuntimeError(f'Étape {stage[0]} en échec ({result.returncode})')
    if stage[0] != '09':
        print(f'  OK : {check_outputs(stage)} fichier(s), {time.perf_counter()-start:.1f} s')
    else:
        print('  Téléchargement 09 terminé ; vérification des sources suivantes.')


def read_csv(path):
    import pandas as pd
    with path.open(encoding='utf-8-sig', newline='') as f:
        head = f.readline()
    sep = ';' if head.count(';') > head.count(',') else ','
    return pd.read_csv(path, sep=sep, dtype=str, encoding='utf-8-sig', low_memory=False)


def numeric(series):
    import pandas as pd
    return pd.to_numeric(series.astype('string').str.replace(',', '.', regex=False), errors='coerce')


def save_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), delimiter=';')
        writer.writeheader()
        writer.writerows(rows)
    print('[AUDIT]', path.relative_to(ROOT))


def audit():
    """Contrôle interne des fichiers finaux, sans confondre COM/DEP/REG.

    Compare des totaux seulement lorsqu'aucune donnée ne manque à chaque
    niveau. Les catégories non marchandes sont identifiées comme scénarios.
    """
    import pandas as pd
    coverage, conservation = [], []
    for year in YEARS:
        for kind, prefixes in CATEGORIES.items():
            path = FINAL / str(year) / f'CAFE_TOURISME_{year}_{kind}_V2.csv'
            if not path.is_file():
                raise FileNotFoundError(f'Fichier final pour audit absent : {path}')
            df = read_csv(path)
            if not {'admin_level', 'geocode'}.issubset(df.columns):
                raise ValueError(f'Colonnes géographiques absentes : {path}')
            if df.duplicated(['admin_level', 'geocode']).any():
                raise ValueError(f'Codes géographiques dupliqués : {path}')
            if df['admin_level'].isna().any() or not df['admin_level'].isin(['COM', 'DEP', 'REG']).all():
                raise ValueError(f'Niveau géographique incorrect : {path}')
            for prefix in prefixes:
                col = f'{prefix}_year'
                if col not in df:
                    raise ValueError(f'Colonne {col} absente : {path}')
                values = numeric(df[col])
                if values.lt(0).any():
                    raise ValueError(f'Valeurs négatives dans {col} : {path}')
                nature = ('SCENARIO_EXPLORATOIRE' if kind == 'NON_MARCHAND'
                          else 'ESTIMATION_COMMUNALE_DEP_BASE_INSEE')
                if prefix == 'camping_nights':
                    nature = 'ESTIMATION_HAUTE_SAISON'
                totals = {}
                for level in ('COM', 'DEP', 'REG'):
                    mask = df.admin_level.eq(level)
                    x = values[mask]
                    complete = len(x) > 0 and x.notna().all()
                    totals[level] = float(x.sum()) if complete else None
                    coverage.append(dict(
                        annee=year, categorie=col, type_tourisme=kind,
                        nature=nature, niveau=level, nombre_territoires=int(mask.sum()),
                        valeurs_disponibles=int(x.notna().sum()),
                        valeurs_manquantes=int(x.isna().sum()),
                        taux_manquant_pct=round(float(x.isna().mean()*100), 2) if len(x) else 100.0,
                        somme_si_complete=totals[level] if complete else '',
                    ))
                for a, b in [('COM', 'DEP'), ('DEP', 'REG'), ('COM', 'REG')]:
                    va, vb = totals[a], totals[b]
                    delta = va-vb if va is not None and vb is not None else None
                    ok = delta is not None and abs(delta) <= max(.01, 1e-9*max(abs(va), abs(vb)))
                    conservation.append(dict(
                        annee=year, categorie=col, controle=f'{a} VS {b}',
                        total_a=va if va is not None else '',
                        total_b=vb if vb is not None else '',
                        ecart=delta if delta is not None else '',
                        statut='OK' if ok else ('INDETERMINE_DONNEES_MANQUANTES' if delta is None else 'ECART'),
                    ))
                months = [f'{prefix}_{m}' for m in MONTHS]
                if all(m in df for m in months):
                    matrix = df[months].apply(numeric)
                    valid = values.notna() & matrix.notna().all(axis=1)
                    delta = (matrix.sum(axis=1, min_count=12) - values).abs()
                    bad = valid & (delta > (.01 + 1e-9*values.abs()))
                    conservation.append(dict(
                        annee=year, categorie=col, controle='12 MOIS VS ANNUEL',
                        total_a=int(valid.sum()), total_b=len(df),
                        ecart=float(delta[bad].max()) if bad.any() else '',
                        statut='ECART' if bad.any() else (
                            'INDETERMINE_DONNEES_MANQUANTES' if (~valid).any() else 'OK'),
                    ))
                else:
                    conservation.append(dict(
                        annee=year, categorie=col, controle='12 MOIS VS ANNUEL',
                        total_a='', total_b='', ecart='', statut='COLONNES_MENSUELLES_ABSENTES',
                    ))
    save_csv(FINAL / 'audit/controle_couverture_2022_2025.csv', coverage)
    save_csv(FINAL / 'audit/controle_conservation_2022_2025.csv', conservation)
    print('\n=== BILAN QUALITÉ ===')
    for year in YEARS:
        rows = [r for r in coverage if r['annee'] == year]
        for r in rows:
            if r['niveau'] == 'COM':
                print(f"{year} {r['categorie']}: COM={r['nombre_territoires']}, "
                      f"manquantes={r['valeurs_manquantes']}, nature={r['nature']}")
    problems = sum(r['statut'] != 'OK' for r in conservation)
    print(f'Contrôles non conformes ou indéterminés : {problems} (voir rapports CSV)')
    return problems


def main():
    a = args_parse()
    stages = select_stages(a)
    print('=== CALCCAFE 2022-2025 ===')
    print('Étapes :', ' -> '.join(s[0] for s in stages))
    try:
        if a.audit_only:
            problems = audit()
        else:
            if not a.verify_only and (not stages or stages[0][0] != '09'):
                check_raw(stages)
            for i, stage in enumerate(stages):
                if a.verify_only:
                    print(f"[{stage[0]}] OK : {check_outputs(stage)} fichier(s)")
                else:
                    run_stage(stage, a.verbose)
                    if stage[0] == '09':
                        check_raw(stages[i+1:])
            problems = audit() if (a.verify_only or any(s[0] == '54' for s in stages)) else 0
        if a.strict_audit and problems:
            print(f'[ÉCHEC QUALITÉ] {problems} contrôle(s) problématique(s)', file=sys.stderr)
            return 2
        print('=== PIPELINE TERMINÉ ===')
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f'[ÉCHEC] {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
