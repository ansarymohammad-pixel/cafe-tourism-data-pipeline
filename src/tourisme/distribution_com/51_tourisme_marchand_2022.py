"""CalcCAFÉ — Étape 51 : nuitées marchandes COM / DEP / REG, 2022–2025.

Compatible avec le script 20 (calage régional des campings manquants).
Les observations INSEE ne sont jamais confondues avec les reconstructions.
Les résultats communaux restent des estimations. Les campings concernent
la haute saison, contrairement aux hôtels et autres hébergements.

Usage : python src/tourisme/distribution_com/51_tourisme_marchand_2022.py
        python src/tourisme/distribution_com/51_tourisme_marchand_2022.py --year 2024
"""
from __future__ import annotations

import argparse
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
PROCESSED = ROOT / 'data' / 'processed' / 'tourisme'
YEARS = (2022, 2023, 2024, 2025)
REGIONS = {
    '11': '75 77 78 91 92 93 94 95', '24': '18 28 36 37 41 45',
    '27': '21 25 39 58 70 71 89 90', '28': '14 27 50 61 76',
    '32': '02 59 60 62 80', '44': '08 10 51 52 54 55 57 67 68 88',
    '52': '44 49 53 72 85', '53': '22 29 35 56',
    '75': '16 17 19 23 24 33 40 47 64 79 86 87',
    '76': '09 11 12 30 31 32 34 46 48 65 66 81 82',
    '84': '01 03 07 15 26 38 42 43 63 69 73 74',
    '93': '04 05 06 13 83 84', '94': '2A 2B',
}
DEP_TO_REG = {dep: reg for reg, deps in REGIONS.items() for dep in deps.split()}
assert len(DEP_TO_REG) == 96
CATEGORIES = {
    'hotels': ('nuites_hotels_estimees', 'Hotels', 'DEP'),
    'campings': ('nuites_campings_estimees', 'Campings', 'DEP'),
    'autres': ('nuites_autres_estimees', 'Autres', 'REG'),
}
MEASURES = [v[0] for v in CATEGORIES.values()]
TOL = 0.01


def lire(path: Path, required):
    if not path.is_file():
        raise FileNotFoundError(f'Source absente : {path}')
    df = pd.read_csv(path, dtype=str, encoding='utf-8-sig', low_memory=False)
    missing = set(required) - set(df.columns)
    if missing:
        raise ValueError(f'{path.name} : colonnes manquantes {sorted(missing)}')
    return df


def convertir(s):
    return pd.to_numeric(s.astype('string').str.replace(',', '.', regex=False), errors='coerce')


def code_geo(series, niveau):
    return series.astype('string').str.upper().str.strip().str.extract(
        rf'(?:^|-)({niveau})-([0-9]{{2}}|2A|2B)$', expand=True
    )[1]


def charger_communes(year):
    path = PROCESSED / str(year) / f'nuites_communales_estimees_{year}.csv'
    required = ['annee_nuitees', 'code_commune', 'code_departement',
                'code_region', *MEASURES,
                'statut_hotels', 'statut_campings', 'statut_autres', 'source_campings']
    df = lire(path, required)
    if df.empty or not df['annee_nuitees'].eq(str(year)).all():
        raise ValueError(f'{year} : millésime incorrect ou fichier vide')
    for key in ('code_commune', 'code_departement', 'code_region'):
        df[key] = df[key].str.strip().str.upper()
    if not df['code_commune'].str.fullmatch(r'(?:[0-9]{5}|2[AB][0-9]{3})', na=False).all():
        raise ValueError(f'{year} : codes de communes invalides')
    if df['code_commune'].duplicated().any():
        raise ValueError(f'{year} : communes en double')
    # Contrôle des départements, y compris Corse (2A/2B).
    expected_dep = df['code_commune'].str[:2]
    if not expected_dep.eq(df['code_departement']).all():
        raise ValueError(f'{year} : incohérence commune / département')
    expected_reg = df['code_departement'].map(DEP_TO_REG)
    if expected_reg.isna().any() or not expected_reg.eq(df['code_region']).all():
        raise ValueError(f'{year} : incohérence département / région')
    for col in MEASURES:
        df[col] = convertir(df[col])
        if df[col].lt(0).any():
            raise ValueError(f'{year} : valeurs négatives dans {col}')
    for category, (col, _, _) in CATEGORIES.items():
        status = df[f'statut_{category}'].fillna('').str.startswith('estimé')
        if not status.eq(df[col].notna()).all():
            raise ValueError(f'{year} : statut incompatible avec valeur pour {category}')
    recomposed = df['statut_campings'].eq('estimé_dep_par_calage_reg')
    if not df.loc[recomposed, 'source_campings'].eq('ESTIME_CALAGE_REG_CAPACITES').all():
        raise ValueError(f'{year} : traçabilité du calage camping incohérente')
    zero = df['statut_campings'].eq('estimé_zero_capacite_insee')
    if zero.any():
        if (not df.loc[zero, 'source_campings'].eq('ZERO_CAPACITE_INSEE').all()
                or not df.loc[zero, 'code_departement'].eq('92').all()
                or not df.loc[zero, 'nuites_campings_estimees'].eq(0).all()
                or not pd.to_numeric(df.loc[zero, 'capacite_campings'], errors='coerce').eq(0).all()
                or int(zero.sum()) != 36):
            raise ValueError(f'{year} : zéro DEP 92 non justifié / capacités incohérentes')
    return df


def charger_observations(year):
    path = PROCESSED / str(year) / f'nuites_{year}.csv'
    df = lire(path, ['GEO', 'Hotels', 'Campings', 'Autres'])
    if 'annee' in df.columns and not df['annee'].eq(str(year)).all():
        raise ValueError(f'{year} : millésime de référence incohérent')
    df['DEP'] = code_geo(df['GEO'], 'DEP')
    df['REG'] = code_geo(df['GEO'], 'REG')
    for col in ('Hotels', 'Campings', 'Autres'):
        df[col] = convertir(df[col])
    return df


def charger_reconstitution(year):
    path = PROCESSED / str(year) / f'controle_reconstitution_campings_{year}.csv'
    df = lire(path, ['annee', 'region', 'departement', 'nuites_dep_reconstituees', 'statut',
                     'total_reg_observe'])
    if not df.empty and not df['annee'].eq(str(year)).all():
        raise ValueError(f'{year} : rapport de reconstitution de mauvaise année')
    rec = df.loc[df['statut'].eq('ESTIME_CALAGE_REG_CAPACITES')].copy()
    if rec['departement'].duplicated().any():
        raise ValueError(f'{year} : département reconstitué en double')
    for col in ('nuites_dep_reconstituees', 'total_reg_observe'):
        rec[col] = convertir(rec[col])
    if rec['nuites_dep_reconstituees'].isna().any() or rec['total_reg_observe'].isna().any():
        raise ValueError(f'{year} : reconstitution déclarée mais sans valeur')
    if rec['nuites_dep_reconstituees'].lt(0).any():
        raise ValueError(f'{year} : reconstitution négative')
    if any(DEP_TO_REG.get(dep) != reg for dep, reg in zip(rec['departement'], rec['region'])):
        raise ValueError(f'{year} : région des départements reconstitués incohérente')
    return rec.set_index('departement')


def consolider(df, year, level, geo_col):
    if level == 'COM':
        out = df[['code_commune', 'code_departement', 'code_region', *MEASURES]].copy()
        out = out.rename(columns={'code_commune': 'geocode'})
        out['nb_communes'] = 1
        for cat, (val, _, _) in CATEGORIES.items():
            out[f'nb_communes_renseignees_{cat}'] = out[val].notna().astype(int)
            out[f'couverture_complete_{cat}'] = out[val].notna()
        out['source_campings'] = df['source_campings'].values
    else:
        records = []
        for code, sub in df.groupby(geo_col, sort=True):
            item = {
                'geocode': code,
                'code_departement': code if level == 'DEP' else pd.NA,
                'code_region': DEP_TO_REG[code] if level == 'DEP' else code,
                'nb_communes': len(sub),
            }
            for cat, (val, _, _) in CATEGORIES.items():
                present = int(sub[val].notna().sum())
                complete = present == len(sub)
                item[f'nb_communes_renseignees_{cat}'] = present
                item[f'couverture_complete_{cat}'] = complete
                item[val] = sub[val].sum(min_count=len(sub)) if complete else np.nan
            sources = set(sub['source_campings'].dropna())
            if 'NON_DISPONIBLE' in sources or not item['couverture_complete_campings']:
                item['source_campings'] = 'NON_DISPONIBLE'
            elif 'ZERO_CAPACITE_INSEE' in sources:
                item['source_campings'] = ('ZERO_CAPACITE_INSEE' if len(sources) == 1
                                           else 'MIXTE_INCLUANT_ZERO_CAPACITE_INSEE')
            elif 'ESTIME_CALAGE_REG_CAPACITES' in sources:
                item['source_campings'] = 'MIXTE_OBSERVE_ET_CALAGE' if len(sources) > 1 else 'ESTIME_CALAGE_REG_CAPACITES'
            else:
                item['source_campings'] = 'OBSERVE_INSEE'
            records.append(item)
        out = pd.DataFrame.from_records(records)
    out.insert(0, 'annee', year)
    out.insert(1, 'admin_level', level)
    out['nuites_total_mixte_estime'] = out[MEASURES].sum(axis=1, min_count=3)
    out['periode_total_mixte'] = 'campings haute saison; hôtels et autres année complète'
    out['type_donnee'] = 'ESTIMATION_ISSUE_SCRIPT_20'
    return out


def verifier(result, obs, rec, year):
    checks = []
    for level, geo_field in (('DEP', 'DEP'), ('REG', 'REG')):
        territories = result.loc[result['admin_level'].eq(level)]
        for cat, (estimated_col, observed_col, source_level) in CATEGORIES.items():
            if source_level != level:
                continue
            reference = obs.loc[obs[geo_field].notna(), [geo_field, observed_col]].copy()
            if reference[geo_field].duplicated().any():
                raise ValueError(f'{year}: observations {cat} dupliquées à {level}')
            checked = territories.merge(reference, left_on='geocode', right_on=geo_field,
                                        how='left', validate='one_to_one')
            for _, r in checked.iterrows():
                code = r['geocode']
                observed = r[observed_col]
                estimate = r[estimated_col]
                complete = bool(r[f'couverture_complete_{cat}'])
                status = 'SOURCE_ABSENTE'
                ref_value = observed
                if pd.notna(observed):
                    status = 'OBSERVE_INSEE'
                elif level == 'DEP' and cat == 'campings' and code in rec.index:
                    status = 'ESTIME_CALAGE_REG_CAPACITES'
                    ref_value = float(rec.loc[code, 'nuites_dep_reconstituees'])
                if complete:
                    if pd.isna(ref_value) or pd.isna(estimate):
                        raise ValueError(f'{year} {cat} {level} {code}: total sans source autorisée')
                    if not np.isclose(float(estimate), float(ref_value), rtol=1e-10, atol=TOL):
                        raise ValueError(f'{year} {cat} {level} {code}: {estimate} != {ref_value}')
                elif pd.notna(estimate):
                    raise ValueError(f'{year} {cat} {level} {code}: total incomplet mais renseigné')
                if (pd.isna(observed) and pd.notna(estimate)
                        and status != 'ESTIME_CALAGE_REG_CAPACITES'):
                    raise ValueError(f'{year} {cat} {level} {code}: estimation sans justification')
                # Un département peut avoir un total reconstitué, mais aucune
                # capacité communale positive ou une couverture incomplète.
                # On le signale sans inventer des nuitées ni bloquer les autres DEP.
                if status == 'ESTIME_CALAGE_REG_CAPACITES' and not complete:
                    status = 'CALAGE_NON_REPARTI_CAPACITES_INSUFFISANTES'
                    print(f'  ATTENTION {year} {cat} {level} {code}: '
                          f'calage {ref_value} non réparti, capacités à vérifier')
                checks.append({
                    'annee': year, 'niveau': level, 'categorie': cat, 'geocode': code,
                    'nuites_source_insee': observed,
                    'nuites_calage_regional': ref_value if status in ('ESTIME_CALAGE_REG_CAPACITES', 'CALAGE_NON_REPARTI_CAPACITES_INSUFFISANTES') else np.nan,
                    'nuites_estimees': estimate, 'couverture_complete': complete,
                    'statut_source': status,
                    'ecart': float(estimate) - float(ref_value) if pd.notna(estimate) and pd.notna(ref_value) else np.nan,
                })
    # Contrôle REG : enregistrer TOUS les écarts sans les faire disparaître.
    # Un écart peut provenir d'arrondis de publication ou d'une incohérence
    # de couverture. Sans les données brutes, on ne le présume pas bénin.
    # Le contrôle n'altère aucun total et le rapport conserve la différence.
    regions = result.loc[result['admin_level'].eq('REG')].set_index('geocode')
    insee_regions = obs.loc[obs['REG'].notna(), ['REG', 'Campings']].drop_duplicates('REG').set_index('REG')
    for region, row in regions.iterrows():
        observed = insee_regions['Campings'].get(region, np.nan)
        estimated = row['nuites_campings_estimees']
        complete = bool(row['couverture_complete_campings'])
        ecart = (float(estimated) - float(observed)
                 if pd.notna(observed) and pd.notna(estimated) else np.nan)
        if pd.notna(observed) and pd.notna(estimated):
            if abs(ecart) <= TOL:
                status = 'REG_CONFORME_TOTAL_INSEE'
            else:
                status = 'ECART_REGIONAL_A_ANALYSER'
                # PAS de seuil arbitraire (1 000, 2 000, ...).
                # Même un faible écart est un désaccord documenté.
                print(f'  ATTENTION {year} camping REG {region}: '
                      f'estimé={estimated:,.0f}, INSEE={observed:,.0f}, '
                      f'écart={ecart:+,.0f} ({100*ecart/observed:+.4f} %)' 
                      if observed != 0 else
                      f'  ATTENTION {year} camping REG {region}: '
                      f'estimé={estimated:,.0f}, INSEE=0, écart={ecart:+,.0f}')
        elif pd.notna(observed) and not complete:
            status = 'REG_INCOMPLET_NUITES_NON_REPARTIES'
            print(f'  ATTENTION {year} camping REG {region}: '
                  'couverture communale incomplète ; total non vérifiable')
        elif pd.notna(observed):
            status = 'REG_SANS_ESTIMATION'
        else:
            status = 'SOURCE_ABSENTE'
        checks.append({
            'annee': year, 'niveau': 'REG', 'categorie': 'campings', 'geocode': region,
            'nuites_source_insee': observed, 'nuites_calage_regional': np.nan,
            'nuites_estimees': estimated, 'couverture_complete': complete,
            'statut_source': status,
            'ecart': ecart,
        })
    return pd.DataFrame(checks)


def run_year(year):
    print(f'\n=== SCRIPT 51 — MARCHAND {year} ===')
    communes = charger_communes(year)
    observations = charger_observations(year)
    reconstitutions = charger_reconstitution(year)
    com = consolider(communes, year, 'COM', 'code_commune')
    dep = consolider(communes, year, 'DEP', 'code_departement')
    reg = consolider(communes, year, 'REG', 'code_region')
    if len(dep) != 96 or len(reg) != 13:
        raise ValueError(f'{year}: couverture inattendue ({len(dep)} DEP, {len(reg)} REG)')
    result = pd.concat([com, dep, reg], ignore_index=True)
    checks = verifier(result, observations, reconstitutions, year)
    folder = PROCESSED / str(year)
    output = folder / f'tourisme_marchand_com_dep_reg_{year}.csv'
    report = folder / f'controle_tourisme_marchand_{year}.csv'
    result.to_csv(output, index=False, encoding='utf-8-sig')
    checks.to_csv(report, index=False, encoding='utf-8-sig')
    print(f'  Territoires: {len(com)} COM, {len(dep)} DEP, {len(reg)} REG')
    for cat, (col, _, _) in CATEGORIES.items():
        print(f'  {cat}: {dep[col].notna().sum()}/96 DEP ; {reg[col].notna().sum()}/13 REG renseignés')
    print('  Sortie:', output)
    print('  Contrôle:', report)
    alerts = checks.loc[checks['statut_source'].isin([
        'ECART_REGIONAL_A_ANALYSER',
        'REG_INCOMPLET_NUITES_NON_REPARTIES',
        'CALAGE_NON_REPARTI_CAPACITES_INSUFFISANTES',
    ])]
    if len(alerts):
        print(f'  QUALITÉ : {len(alerts)} anomalie(s) à examiner dans le rapport. '
              'NE PAS considérer les résultats comme intégralement validés.')
    else:
        print('  QUALITÉ : aucune anomalie de ces trois types détectée.')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--year', type=int, choices=YEARS)
    args = ap.parse_args()
    for year in ([args.year] if args.year else YEARS):
        run_year(year)
    print('\n=== SCRIPT 51 TERMINÉ ===')


if __name__ == '__main__':
    main()
