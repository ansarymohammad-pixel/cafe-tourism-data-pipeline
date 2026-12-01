"""CalcCAFE — 33_retirees.py : base des seniors et scenario retraite 2022–2025.

Source : data/processed/population/{year}/residents_{year}.csv (script 02).
Sortie : data/processed/population/retirees_2022_2025.csv

IMPORTANT : seniors (65 ans et plus) != retraites. Par defaut, `retirees` est
vide (non observe) et `residents_seniors` est renseigne. L'option
--scenario-seniors affecte `retirees` = `residents_seniors` comme scenario
EXPLORATOIRE_NON_VALIDE, jamais comme une observation. Ne pas utiliser ce
scenario comme statistique officielle. L'indicateur observable a rechercher
ensuite est « retraites ou preretraites » dans l'INSEE POP5.

Usage : python src/population/33_retirees.py
        python src/population/33_retirees.py --scenario-seniors
"""
from __future__ import annotations

import argparse
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
INPUT = ROOT / 'data' / 'processed' / 'population'
OUT = INPUT / 'retirees_2022_2025.csv'
REPORT = INPUT / 'controle_retirees_2022_2025.txt'
YEARS = (2022, 2023, 2024, 2025)
KEY = ['geocode', 'admin_level', 'year', 'age_group', 'sex']
ORDER = ['geocode', 'admin_level', 'year', 'age_group', 'sex',
         'residents_seniors', 'retirees', 'source_year',
         'data_status', 'retirees_status', 'method']


def load(year: int, folder: Path) -> pd.DataFrame:
    path = folder / str(year) / f'residents_{year}.csv'
    if not path.is_file():
        raise FileNotFoundError(f'Fichier absent : {path}')
    df = pd.read_csv(path, sep=';', encoding='utf-8-sig',
                     dtype={'geocode': 'string', 'sex': 'string'}, low_memory=False)
    needed = set(KEY + ['residents', 'source_year', 'data_status'])
    missing = needed - set(df.columns)
    if missing:
        raise ValueError(f'{path.name}: colonnes absentes {sorted(missing)}')
    df['geocode'] = df['geocode'].str.strip().str.upper()
    mask_digit = df['geocode'].str.fullmatch(r'\d{1,5}', na=False)
    df.loc[mask_digit, 'geocode'] = df.loc[mask_digit, 'geocode'].str.zfill(5)
    df['admin_level'] = df['admin_level'].astype('string').str.strip().str.upper()
    df['age_group'] = df['age_group'].astype('string').str.strip()
    df['sex'] = df['sex'].str.strip().str.upper().replace({'MALE':'M', 'FEMALE':'F'})
    df['year'] = pd.to_numeric(df['year'], errors='raise').astype(int)
    if not df['year'].eq(year).all():
        raise ValueError(f'{path.name}: annee incoherente')
    if (~df['admin_level'].isin(['COM','DEP','REG'])).any():
        raise ValueError(f'{path.name}: niveaux geographiques inattendus')
    if (~df['sex'].isin(['M','F'])).any():
        raise ValueError(f'{path.name}: sexes inattendus')
    if df['geocode'].isna().any() or df['geocode'].eq('').any():
        raise ValueError(f'{path.name}: geocode manquant')
    if df.duplicated(KEY).any():
        raise ValueError(f'{path.name}: doublon territoire/annee/age/sexe')
    df = df.loc[df['age_group'].eq('seniors')].copy()
    if df.empty:
        raise ValueError(f'{path.name}: aucune categorie seniors')
    df['residents_seniors'] = pd.to_numeric(df['residents'], errors='coerce')
    if df['residents_seniors'].lt(0).any():
        raise ValueError(f'{path.name}: valeurs negatives')
    if df['source_year'].isna().any() or df['data_status'].isna().any():
        raise ValueError(f'{path.name}: provenance manquante')
    return df


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input-dir', type=Path, default=INPUT)
    p.add_argument('--output', type=Path, default=OUT)
    p.add_argument('--scenario-seniors', action='store_true',
                   help='Scenario non valide : tous les residents seniors seraient retraites')
    args = p.parse_args()

    dfs = [load(y, args.input_dir) for y in YEARS]
    result = pd.concat(dfs, ignore_index=True)
    result['retirees'] = (result['residents_seniors'] if args.scenario_seniors
                          else pd.Series(float('nan'), index=result.index))
    result['retirees_status'] = ('SCENARIO_SENIORS_NON_VALIDE' if args.scenario_seniors
                                  else 'NON_DISPONIBLE_POP5_A_INTEGRER')
    result['method'] = ('HYPOTHESE_TOUS_65_PLUS_RETRAITES' if args.scenario_seniors
                         else 'AUCUNE_ESTIMATION')
    result = result[ORDER].sort_values(
        ['year', 'admin_level', 'geocode', 'sex'], kind='stable'
    ).reset_index(drop=True)

    # Controle des nombres de territoires, absences et non-double-comptage.
    notes = ['CalcCAFE — Retraites / Seniors 2022–2025',
             'Ne jamais additionner COM, DEP, REG entre eux.',
             'Seniors (65+) ne sont PAS equivalant aux retraites.',
             f'Scenario seniors active : {args.scenario_seniors}', '']
    for (year, level), group in result.groupby(['year','admin_level'], sort=True):
        n = group['geocode'].nunique()
        missing = int(group['residents_seniors'].isna().sum())
        notes.append(f'{year} {level}: {n} territoires, {len(group)} lignes, '
                     f'{missing} effectifs de seniors absents')
        print(f'[OK] {year} {level}: {n} territoires ; {missing} valeurs manquantes')
    if result.duplicated(KEY).any():
        raise ValueError('Sortie : clef dupliquee')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(args.output, sep=';', index=False, encoding='utf-8-sig',
                  float_format='%.5f')
    report = args.output.parent / 'controle_retirees_2022_2025.txt'
    report.write_text('\n'.join(notes) + '\n', encoding='utf-8')
    print(f'\n[OK] {len(result):,} lignes : {args.output}')
    print(f'[OK] Rapport : {report}')
    if args.scenario_seniors:
        print('[ATTENTION] retirees = seniors : SCENARIO NON VALIDE ; remplacer par POP5.')
    else:
        print('[NOTE] retirees est VIDE, pas zero : obtenir la variable POP5 (retraites/preretraites).')


if __name__ == '__main__':
    main()
