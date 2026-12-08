"""CalcCAFE — Retraités/préretraités (POP5 type d'activité) et seniors 2022–2025.

Usage: python src/population/33_retirees.py

Sources: data/processed/population/{year}/residents_{year}.csv (seniors),
         data/raw/population/TD_POP5_2022_csv.zip (INSEE RP 2022),
         data/raw/population/pop5_retirees_2023.csv (extraction 2023 type d'activité).

L'import POP5 accepte le format long avec GEO/CODGEO, SEXE, AGEQ65, TACTR,
OBS_VALUE ou un CSV normalisé geocode,sex,age_group,retirees.
2024–2025: recopie explicite du millésime 2023 (proxy), jamais observation.
Les territoires sans source restent manquants. Pas de scénario seniors=retraités.
"""
from __future__ import annotations

import argparse
import io
import re
import zipfile
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
INPUT = ROOT / 'data' / 'processed' / 'population'
RAW = ROOT / 'data' / 'raw' / 'population'
OUT = INPUT / 'retirees_2022_2025.csv'
YEARS = (2022, 2023, 2024, 2025)
KEY = ['geocode', 'admin_level', 'year', 'age_group', 'sex']
ORDER = KEY + ['residents_seniors', 'retirees', 'source_year',
               'data_status', 'retirees_status', 'method']



def geo_code(value):
    s = str(value).strip().upper()
    if '-' in s:
        s = s.rsplit('-', 1)[-1]
    return s.zfill(5) if s.isdigit() and len(s) <= 5 else s


def load_seniors(year, folder):
    path = folder / str(year) / f'residents_{year}.csv'
    if not path.is_file():
        raise FileNotFoundError(f'Résidents absents : {path}')
    df = pd.read_csv(path, sep=';', encoding='utf-8-sig', dtype=str)
    needed = set(KEY + ['residents', 'source_year', 'data_status'])
    if missing := needed - set(df):
        raise ValueError(f'{path.name}: colonnes absentes {sorted(missing)}')
    df = df.loc[df['age_group'].eq('seniors')].copy()
    df['geocode'] = df['geocode'].map(geo_code)
    df['year'] = year
    df['sex'] = df['sex'].str.strip().str.upper().replace({'MALE':'M','FEMALE':'F'})
    df['admin_level'] = df['admin_level'].str.strip().str.upper()
    if df.duplicated(KEY).any():
        raise ValueError(f'{path}: doublons seniors')
    df['residents_seniors'] = pd.to_numeric(df['residents'].str.replace(',', '.', regex=False), errors='coerce')
    if df['residents_seniors'].lt(0).any():
        raise ValueError(f'{path}: seniors négatifs')
    return df[KEY + ['residents_seniors','source_year','data_status']]


def open_source(path):
    if path.suffix.lower() == '.zip':
        with zipfile.ZipFile(path) as archive:
            candidates = [p for p in archive.namelist() if p.lower().endswith('.csv') and not p.startswith('__MACOSX')]
            if not candidates:
                raise ValueError(f'{path}: ZIP sans CSV')
            target = next((p for p in candidates if 'pop5' in p.lower() and 'com' in p.lower()),
                          next((p for p in candidates if 'pop5' in p.lower()), candidates[0]))
            with archive.open(target) as f:
                data = f.read()
        return pd.read_csv(io.BytesIO(data), sep=None, engine='python', dtype=str, encoding='utf-8-sig')
    return pd.read_csv(path, sep=None, engine='python', dtype=str, encoding='utf-8-sig')


def parse_pop5(path):
    """Strict: only verified retirement category, never marital POP5 columns."""
    df = open_source(path)
    df.columns = [str(c).strip().upper() for c in df.columns]
    names = set(df.columns)
    geo_col = next((c for c in ['GEOCODE','CODGEO','GEO'] if c in names), None)
    sex_col = next((c for c in ['SEX','SEXE'] if c in names), None)
    age_col = next((c for c in ['AGE_GROUP','AGEQ65','AGE','AGEQ80_14'] if c in names), None)
    val_col = next((c for c in ['RETIREES','OBS_VALUE','VALEUR','VALUE','OBS_VALUE_NIVEAU'] if c in names), None)
    activity_col = next((c for c in ['TACTR','ACTIVITY_TYPE','TYPE_ACTIVITE','TYP_ACT'] if c in names), None)
    if not (geo_col and sex_col and age_col and val_col):
        raise ValueError(f'{path.name}: schéma POP5 non reconnu. Colonnes initiales : {list(df.columns[:20])}. '
                         'Fournir un CSV long: geocode;sex;age_group;retirees (catégorie retraités uniquement), '
                         'ou GEO;SEXE;AGEQ65;TACTR;OBS_VALUE.')
    if activity_col:
        df = df.loc[df[activity_col].astype(str).str.strip().isin(['21', 'RETRAITES', 'RETRAITÉS'])].copy()
        if df.empty:
            raise ValueError(f'{path.name}: aucune ligne TACTR=21 (retraités/préretraités)')
    elif val_col != 'RETIREES':
        raise ValueError(f'{path.name}: variable TACTR absente : impossible de distinguer les retraités')
    df['geocode'] = df[geo_col].map(geo_code)
    df['sex'] = df[sex_col].astype(str).str.strip().str.upper().replace(
        {'1':'M','2':'F','H':'M','FEMME':'F','HOMME':'M','MALE':'M','FEMALE':'F'})
    df['age_group'] = df[age_col].astype(str).str.strip().str.lower()
    df['age_group'] = df['age_group'].replace({'065':'seniors','65+':'seniors',
                                             '65 ans ou plus':'seniors','65 et plus':'seniors'})
    df['retirees'] = pd.to_numeric(df[val_col].astype(str).str.replace(',', '.', regex=False), errors='coerce')
    # Full age groups only. Omit totals and all-sex rows to prevent double counting.
    df = df.loc[df['sex'].isin(['M','F']) & ~df['age_group'].isin(['ensemble','_t','total','_z'])].copy()
    if df.empty:
        raise ValueError(f'{path.name}: aucune ventilation sexe/âge exploitable')
    if df['retirees'].lt(0).any():
        raise ValueError(f'{path.name}: valeurs négatives')
    if df.duplicated(['geocode','sex','age_group']).any():
        raise ValueError(f'{path.name}: lignes en double, vérifier les dimensions INSEE')
    return df[['geocode','sex','age_group','retirees']]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--input-dir', type=Path, default=INPUT)
    ap.add_argument('--raw-dir', type=Path, default=RAW)
    ap.add_argument('--output', type=Path, default=OUT)
    args = ap.parse_args()

    seniors = {year: load_seniors(year, args.input_dir) for year in YEARS}
    # Source candidates are explicit. Never infer retirees from an unrelated POP5 table.
    observed = {}
    for year, filenames in {
        2022: ['TD_POP5_2022_csv.zip', 'pop5_retirees_2022.csv'],
        2023: ['pop5_retirees_2023.csv', 'pop5_retirees_2023.zip'],
    }.items():
        source = next((args.raw_dir / name for name in filenames if (args.raw_dir / name).is_file()), None)
        if source is not None:
            observed[year] = parse_pop5(source)
            print(f'[POP5 {year}] {len(observed[year]):,} observations : {source.name}')
        else:
            print(f'[POP5 {year}] source absente ; retraités laissés vides')

    all_years = []
    for year in YEARS:
        senior = seniors[year].copy()
        senior['retirees'] = float('nan')
        senior['retirees_status'] = 'NON_DISPONIBLE_POP5'
        senior['method'] = 'SENIORS_RESIDENTS_NON_EQUIVALENTS_RETRAITES'
        source_year = year if year in observed else (2023 if year >= 2024 and 2023 in observed else None)
        if source_year is not None:
            pop = observed[source_year].copy()
            # Harmonise with the target population's territorial inventory.
            territories = senior[['geocode','admin_level']].drop_duplicates()
            pop = pop.merge(territories, on='geocode', how='inner', validate='many_to_one')
            pop['year'] = year
            pop['residents_seniors'] = float('nan')
            pop['source_year'] = source_year
            pop['data_status'] = 'OBSERVE_INSEE_POP5' if year == source_year else 'PROXY_2023_NON_OBSERVE'
            pop['retirees_status'] = pop['data_status']
            pop['method'] = 'INSEE_POP5_TACTR_21' if year == source_year else 'REPORT_POP5_2023_SANS_PROJECTION'
            # Seniors values merge to 65+ POP5 row if that bin exists.
            main_age = pop.loc[pop['age_group'].eq('seniors')].copy()
            other_ages = pop.loc[~pop['age_group'].eq('seniors')].copy()
            if not main_age.empty:
                senior = senior.merge(main_age[['geocode','admin_level','sex','retirees','retirees_status','method']],
                                      on=['geocode','admin_level','sex'],how='left',suffixes=('','_pop'),validate='one_to_one')
                for c in ['retirees','retirees_status','method']:
                    p = c+'_pop'
                    if p in senior:
                        senior[c] = senior[p].combine_first(senior[c])
                        senior.drop(columns=p,inplace=True)
                mask = senior['retirees'].notna()
                senior.loc[mask,'source_year'] = source_year
                senior.loc[mask,'data_status'] = 'OBSERVE_INSEE_POP5' if year == source_year else 'PROXY_2023_NON_OBSERVE'
            all_years.append(pd.concat([senior[ORDER], other_ages[ORDER]], ignore_index=True))
        else:
            all_years.append(senior[ORDER])
    result = pd.concat(all_years, ignore_index=True)
    if result.duplicated(KEY).any():
        raise ValueError('Doublons dans la sortie')
    result = result.sort_values(['year','admin_level','geocode','age_group','sex'],kind='stable')
    args.output.parent.mkdir(parents=True,exist_ok=True)
    result.to_csv(args.output,sep=';',index=False,encoding='utf-8-sig',float_format='%.5f')
    report = args.output.parent / 'controle_retirees_2022_2025.txt'
    lines = ['CalcCAFE retraités POP5 2022-2025','Ne jamais additionner COM/DEP/REG.',
             '2024 et 2025 = PROXY 2023 uniquement si 2023 existe.',
             'Les 65+ ne sont pas tous retraités.']
    for (year,level),g in result.groupby(['year','admin_level']):
        msg = f'{year} {level}: {g.geocode.nunique()} territoires, {g.retirees.notna().sum()} effectifs POP5 renseignés'
        lines.append(msg);print(msg)
    report.write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(f'[OK] {args.output}\n[OK] {report}')

if __name__ == '__main__':
    main()
