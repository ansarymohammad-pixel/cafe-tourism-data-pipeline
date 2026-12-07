"""CalcCAFE – nuitées communales 2022–2025 avec récupération régionale des campings.

Conserve les totaux départementaux INSEE observés. Lorsqu'un total de camping
DEP manque et qu'un total REG officiel du même millésime est disponible,
répartit le résidu régional entre départements manquants proportionnellement
à leurs capacités de camping de la même année. Les communes sont ensuite
estimées proportionnellement à leur capacité au sein de chaque département.
Aucun total régional absent n'est inventé.
"""
from pathlib import Path
import argparse
import pandas as pd
import numpy as np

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
CONFIG = (
    ('hotels', 'code_departement', 'Hotels', 'capacite_hotels'),
    ('campings', 'code_departement', 'Campings', 'capacite_campings'),
    ('autres', 'code_region', 'Autres', 'capacite_autres'),
)


def read_csv(path, required):
    if not path.is_file():
        raise FileNotFoundError(f'Source manquante : {path}')
    df = pd.read_csv(path, dtype=str, encoding='utf-8-sig', low_memory=False)
    missing = set(required) - set(df.columns)
    if missing:
        raise ValueError(f'{path.name} : colonnes manquantes {sorted(missing)}')
    return df


def territory_code(geo, kind):
    geo = geo.astype('string').str.strip().str.upper()
    return geo.str.extract(rf'(?:^|-)'+kind+r'-([0-9]{2}|2A|2B)$', expand=False)


def prepare_nights(year):
    path = PROCESSED / str(year) / f'nuites_{year}.csv'
    n = read_csv(path, ('niveau', 'GEO', 'Hotels', 'Campings', 'Autres'))
    if 'annee' in n.columns and n['annee'].dropna().unique().tolist() != [str(year)]:
        raise ValueError(f'{path.name} : années inattendues')
    n['code_departement'] = territory_code(n['GEO'], 'DEP')
    n['code_region'] = territory_code(n['GEO'], 'REG')
    for category in ('Hotels', 'Campings', 'Autres'):
        n[category] = pd.to_numeric(n[category], errors='coerce')
    return n


def prepare_capacities(year):
    path = PROCESSED / str(year) / f'capacites_communales_{year}.csv'
    cols = ('code_commune', 'code_departement', 'capacite_hotels',
            'capacite_campings', 'capacite_autres')
    c = read_csv(path, cols)
    if 'annee_capacite' in c.columns and c['annee_capacite'].dropna().unique().tolist() != [str(year)]:
        raise ValueError(f'{path.name} : années de capacités inattendues')
    c['code_commune'] = c['code_commune'].str.upper().str.strip()
    c['code_departement'] = c['code_departement'].str.upper().str.strip()
    if c['code_commune'].duplicated().any():
        raise ValueError(f'{year} : codes communaux dupliqués')
    c['code_region'] = c['code_departement'].map(DEP_TO_REG)
    if c['code_region'].isna().any():
        raise ValueError(f'{year} : département sans région')
    for col in ('capacite_hotels', 'capacite_campings', 'capacite_autres'):
        c[col] = pd.to_numeric(c[col], errors='coerce')
        if c[col].lt(0).any():
            raise ValueError(f'{year} : capacités négatives dans {col}')
    return c


def complete_camping_departments(n, c, year):
    """Calage strict sur total REG observé, sans extrapolation temporelle.

    La différence REG - somme des DEP connus est répartie seulement entre
    les DEP dont la valeur est manquante. Les unités/périodes étant celles
    du même champ Campings issu du script 13.
    """
    n = n.copy()
    n['camping_provenance'] = np.where(
        n['Campings'].notna(), 'OBSERVE_INSEE', 'NON_DISPONIBLE')
    dep_mask = n['niveau'].eq('DEP')
    reg_mask = n['niveau'].eq('REG')
    dep = n.loc[dep_mask].copy()
    reg = n.loc[reg_mask].copy()
    # Ne pas confondre codes géographiques non reconnus (NA) et vrais doublons.
    for subset, code_col, level in (
        (dep, 'code_departement', 'DEP'),
        (reg, 'code_region', 'REG'),
    ):
        invalid = subset.loc[subset[code_col].isna(), ['niveau', 'GEO']]
        if not invalid.empty:
            raise ValueError(
                f'{year} {level}: {len(invalid)} code(s) non reconnu(s) par '
                f'territory_code : {invalid.head(15).to_dict("records")}. '
                'Vérifier le format GEO dans les nuitées du script 13.'
            )
        duplicate_rows = subset.loc[
            subset[code_col].duplicated(keep=False),
            ['niveau', 'GEO', code_col, 'Campings']
        ]
        if not duplicate_rows.empty:
            raise ValueError(
                f'{year} {level}: vrais doublons pour {code_col}: '
                f'{duplicate_rows.head(15).to_dict("records")}'
            )
    dep['region'] = dep['code_departement'].map(DEP_TO_REG)
    if dep['region'].isna().any():
        raise ValueError('Départements sans région dans le fichier INSEE')
    capa = c.groupby('code_departement')['capacite_campings'].agg(
        capacity=lambda x: x.sum(min_count=1), complete=lambda x: x.notna().all())
    records = []
    for regcode, items in dep.groupby('region'):
        r = reg.loc[reg['code_region'].eq(regcode)]
        regional_total = r['Campings'].iloc[0] if len(r) == 1 else np.nan
        missing = items.loc[items['Campings'].isna()]
        if missing.empty:
            continue
        known_total = items['Campings'].sum(min_count=1)
        known_total = 0.0 if pd.isna(known_total) else float(known_total)
        reason = None
        if pd.isna(regional_total):
            reason = 'TOTAL_REGION_INDISPONIBLE'
        elif regional_total < known_total - 0.01:
            reason = 'INCOHERENCE_REGION_INF_DEP'
        elif len(items) != len(REGIONS[regcode].split()):
            reason = 'DEPARTEMENTS_REGION_INCOMPLETS'
        weights = []
        for idx, row in missing.iterrows():
            code = row['code_departement']
            w = capa.loc[code] if code in capa.index else None
            weights.append((idx, code, None if w is None else float(w['capacity']) if pd.notna(w['capacity']) else None,
                            False if w is None else bool(w['complete'])))
        if reason is None and (any(w is None or not ok for _, _, w, ok in weights)):
            reason = 'CAPACITES_INCOMPLETES'
        if reason is None and sum(w for _, _, w, _ in weights) <= 0 and regional_total - known_total > 0.01:
            reason = 'AUCUNE_CAPACITE_POSITIVE'
        residual = float(regional_total) - known_total if pd.notna(regional_total) else np.nan
        # Numerical noise in published figures can be tolerated but is tracked.
        if reason is None and residual < -0.01:
            reason = 'RESIDU_NEGATIF'
        if reason is None:
            residual = max(0.0, residual)
            weight_sum = sum(w for _, _, w, _ in weights)
            for idx, code, weight, _ in weights:
                value = residual * weight / weight_sum if weight_sum > 0 else 0.0
                n.loc[idx, 'Campings'] = value
                n.loc[idx, 'camping_provenance'] = 'ESTIME_CALAGE_REG_CAPACITES'
                records.append({'annee':year,'region':regcode,'departement':code,
                                'total_reg_observe':regional_total,'total_dep_connus':known_total,
                                'residu_region':residual,'capacite_dep':weight,
                                'nuites_dep_reconstituees':value,'statut':'ESTIME_CALAGE_REG_CAPACITES'})
            # Conservation within tolerance; no rounding before checks.
            calculated = n.loc[dep_mask & n['code_departement'].isin(items['code_departement']), 'Campings'].sum()
            if not np.isclose(calculated, regional_total, rtol=1e-10, atol=0.01):
                raise ValueError(f'{year} REG {regcode}: calage non conservatif')
        else:
            for _, code, w, _ in weights:
                records.append({'annee':year,'region':regcode,'departement':code,
                                'total_reg_observe':regional_total,'total_dep_connus':known_total,
                                'residu_region':residual,'capacite_dep':w,
                                'nuites_dep_reconstituees':np.nan,'statut':reason})
    report = pd.DataFrame(records, columns=['annee','region','departement','total_reg_observe',
        'total_dep_connus','residu_region','capacite_dep','nuites_dep_reconstituees','statut'])
    dest = PROCESSED / str(year) / f'controle_reconstitution_campings_{year}.csv'
    report.to_csv(dest, index=False, encoding='utf-8-sig')
    if not report.empty:
        print(f'  camping {year}: {report.statut.value_counts().to_dict()}')
    return n


def allocate(c, n, category, group_col, night_col, capacity_col):
    group_cols = [group_col, night_col]
    if category == 'campings':
        group_cols.append('camping_provenance')
    groups = n.loc[n[group_col].notna(), group_cols].copy()
    if groups[group_col].duplicated().any():
        raise ValueError(f'{category} : plusieurs totaux pour un même territoire')
    groups = groups.rename(columns={night_col: 'total_observe'})
    merged = c[[group_col, capacity_col]].merge(groups, on=group_col, how='left', validate='many_to_one')
    capacity = merged[capacity_col]
    capacity_sum = capacity.groupby(merged[group_col]).transform('sum', min_count=1)
    incomplete = capacity.isna().groupby(merged[group_col]).transform('any')
    valid = merged['total_observe'].notna() & (capacity_sum > 0) & (~incomplete)
    estimates = (merged['total_observe'] * capacity / capacity_sum).where(valid)
    # Cas documenté par les fichiers INSEE de chaque millésime : les 36
    # communes des Hauts-de-Seine n'ont aucun camping ni emplacement.
    # Un total DEP=0 reconstitué par calage REG doit alors conduire à zéro
    # nuitée dans chaque commune, même si la somme des capacités vaut 0.
    # Ce n'est PAS une nuitée directement observée par INSEE.
    zero_92 = pd.Series(False, index=merged.index)
    if category == 'campings':
        d92 = merged[group_col].eq('92')
        if d92.any():
            c92 = capacity[d92]
            total92 = merged.loc[d92, 'total_observe']
            source92 = merged.loc[d92, 'camping_provenance']
            # Refuser une mise à zéro si une capacité est inconnue ou positive.
            if (len(c92) == 36 and c92.notna().all() and c92.eq(0).all()
                    and total92.notna().all() and total92.eq(0).all()
                    and source92.eq('ESTIME_CALAGE_REG_CAPACITES').all()):
                zero_92.loc[d92] = True
                estimates.loc[d92] = 0.0
                print('  campings DEP 92 : 36 communes = 0 nuitée '
                      '(capacités INSEE nulles et calage régional nul)')
            else:
                print('  ATTENTION campings DEP 92 : hypothèses du zéro non '
                      'satisfaites, valeurs manquantes conservées')
    result_col = f'nuites_{category}_estimees'
    status_col = f'statut_{category}'
    c[result_col] = estimates.to_numpy()
    c[status_col] = np.select(
        [merged['total_observe'].isna(), incomplete, capacity_sum.isna() | capacity_sum.le(0)],
        ['nuitées territoriales absentes', 'capacités communales incomplètes', 'capacité territoriale nulle'],
        default='estimé',
    )
    if category == 'campings':
        reconstituted = merged['camping_provenance'].eq('ESTIME_CALAGE_REG_CAPACITES') & valid
        c.loc[reconstituted.to_numpy(), status_col] = 'estimé_dep_par_calage_reg'
        c.loc[zero_92.to_numpy(), status_col] = 'estimé_zero_capacite_insee'
        c['source_campings'] = merged['camping_provenance'].fillna('NON_DISPONIBLE').to_numpy()
        c.loc[zero_92.to_numpy(), 'source_campings'] = 'ZERO_CAPACITE_INSEE'
    check = c.loc[c[status_col].str.startswith('estimé')].groupby(group_col)[result_col].sum()
    ref = groups.set_index(group_col)['total_observe'].reindex(check.index)
    if not np.allclose(check.to_numpy(), ref.to_numpy(), rtol=1e-10, atol=1e-5):
        raise ValueError(f'{category} : échec du contrôle de conservation')
    print(f'  {category}: {check.shape[0]} territoires répartis, {c[result_col].notna().sum()} communes')
    return c


def run_year(year):
    print(f'\n=== RÉPARTITION {year} ===')
    c = prepare_capacities(year)
    n = complete_camping_departments(prepare_nights(year), c, year)
    for category, group_col, night_col, capacity_col in CONFIG:
        c = allocate(c, n, category, group_col, night_col, capacity_col)
    c.insert(0, 'annee_nuitees', year)
    c['methode'] = 'Répartition selon capacités communales; camping: calage régional si DEP absent; zéro conditionnel INSEE DEP92'
    c['nuites_total_mixte_estime'] = c[
        ['nuites_hotels_estimees','nuites_campings_estimees','nuites_autres_estimees']
    ].sum(axis=1, min_count=3)
    c['periode_total_mixte'] = 'mixte : campings haute saison uniquement'
    dest = PROCESSED / str(year) / f'nuites_communales_estimees_{year}.csv'
    cols = ['annee_nuitees','code_region','code_departement','code_commune',
            'capacite_hotels','capacite_campings','capacite_autres',
            'nuites_hotels_estimees','nuites_campings_estimees','nuites_autres_estimees',
            'statut_hotels','statut_campings','statut_autres','source_campings',
            'nuites_total_mixte_estime','periode_total_mixte','methode']
    c[cols].to_csv(dest, index=False, encoding='utf-8-sig')
    print(f'  Sortie: {dest}')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--year', type=int, choices=YEARS)
    a = p.parse_args()
    for y in [a.year] if a.year else YEARS:
        run_year(y)


if __name__ == '__main__':
    main()
