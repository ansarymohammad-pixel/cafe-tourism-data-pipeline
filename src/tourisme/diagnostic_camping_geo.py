"""CalcCAFE - diagnostic cible camping COM/DEP/REG (lecture seule).
Depuis la racine du depot : python diagnostic_camping_geo.py
N'altère aucun résultat existant ; écrit seulement un nouveau CSV d'audit.
"""
from pathlib import Path
import csv
import pandas as pd

ROOT = Path.cwd()
BASE = ROOT / 'data' / 'processed' / 'tourisme'
AUDIT = ROOT / 'data' / 'final' / 'tourisme' / 'audit'
YEARS = range(2022, 2026)

def read(path):
    if not path.is_file():
        print('[ABSENT]', path)
        return None
    with path.open(encoding='utf-8-sig', newline='') as f:
        h = f.readline()
    sep = ';' if h.count(';') > h.count(',') else ','
    return pd.read_csv(path, sep=sep, dtype=str, encoding='utf-8-sig', low_memory=False)

def num(x):
    return pd.to_numeric(x.astype('string').str.replace(',', '.', regex=False), errors='coerce')

results = []
for year in YEARS:
    print(f'\n=== {year} ===')
    source = BASE / str(year) / f'nuites_communales_estimees_{year}.csv'
    df = read(source)
    if df is None:
        continue
    required = {'code_commune','code_departement','statut_campings','capacite_campings','nuites_campings_estimees'}
    missing_cols = required - set(df.columns)
    if missing_cols:
        print('Colonnes absentes :', sorted(missing_cols)); continue
    for col in ['code_commune','code_departement','statut_campings']:
        df[col] = df[col].astype('string').str.strip().str.upper()
    df['capacite_num'] = num(df['capacite_campings'])
    df['nuites_num'] = num(df['nuites_campings_estimees'])
    print('Communes dans le script 20 :', len(df), '| codes uniques :', df['code_commune'].nunique())
    print('Statuts camping (ensemble) :\n', df['statut_campings'].fillna('SANS_STATUT').value_counts().to_string())
    problem = df[df['nuites_num'].isna()].copy()
    if problem.empty:
        print('Aucune nuitée camping manquante dans le script 20')
        continue
    for dep, group in problem.groupby('code_departement', dropna=False):
        all_dep = df[df['code_departement'].eq(dep)]
        statuses = group['statut_campings'].fillna('SANS_STATUT').value_counts().to_dict()
        for status, n in statuses.items():
            results.append({'annee':year,'code_departement':str(dep),'statut_campings':status,
               'communes_manquantes':int(n),'communes_dep_script20':len(all_dep),
               'capacites_absentes_dans_groupe':int(group['capacite_num'].isna().sum()),
               'capacites_nulles_dans_groupe':int(group['capacite_num'].eq(0).sum()),
               'capacites_positives_dans_groupe':int(group['capacite_num'].gt(0).sum()),
               'exemples_codes_communes':','.join(group['code_commune'].dropna().head(8))})
        print(f"DEP {dep}: {len(group)} manquantes / {len(all_dep)} lignes, statuts={statuses}, "
              f"capacites absentes={group['capacite_num'].isna().sum()}, "
              f"nulles={group['capacite_num'].eq(0).sum()}, positives={group['capacite_num'].gt(0).sum()}")
    paris = df.loc[df['code_departement'].eq('75'), 'code_commune'].dropna()
    if len(paris):
        arr = paris.str.fullmatch(r'751(?:0[1-9]|1\d|20)').fillna(False)
        print('PARIS :',len(paris),'lignes COM dans script 20 ;',int(arr.sum()),
              'codes arrondissement (75101...75120) ; 75056 présent =',bool(paris.eq('75056').any()))
        if bool(arr.any()) and bool(paris.eq('75056').any()):
            print('  [ATTENTION] Paris et arrondissements coexistent : vérifier le double comptage / COG !')

if results:
    AUDIT.mkdir(parents=True, exist_ok=True)
    target = AUDIT / 'diagnostic_causes_camping_geo_2022_2025.csv'
    try:
        pd.DataFrame(results).sort_values(['annee','code_departement','statut_campings']).to_csv(
            target,sep=';',index=False,encoding='utf-8-sig')
        print('\n[OK] Rapport :', target)
    except PermissionError:
        target = ROOT / 'diagnostic_causes_camping_geo_2022_2025.csv'
        pd.DataFrame(results).to_csv(target,sep=';',index=False,encoding='utf-8-sig')
        print('\n[ATTENTION] Dossier audit verrouille ; rapport ecrit ici :',target)
else:
    print('\nAucun cas problematique releve dans les fichiers disponibles.')
