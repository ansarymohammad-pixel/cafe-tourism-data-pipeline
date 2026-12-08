"""CalcCAFE | 32_students.py | Mobilite etudes : COM / DEP / REG, 2022–2025.

Source : data/processed/mobilite/consolide/mobilite_consolidee_2022_2025.csv
Referentiel : COG INSEE 2026 (TYPECOM=COM), telecharge une seule fois.

Produits :
 - students_totaux_2022_2025.csv (COM uniquement ; compatibilite)
 - students_totaux_COM_DEP_REG_2022_2025.csv (trois niveaux DISTINCTS)
 - students_codes_hors_cog_2026.csv (codes non appariés)
 - students_controles_geographiques_2022_2025.csv
 - students_age_sexe_ESTIME_2022_2025.csv (OPTIONNEL ; COM uniquement)

IMPORTANT : un total DEP/REG de la source ne peut etre tenu pour complet si
les communes du millesime source ne concordent pas avec le COG 2026, ou si
certains effectifs sont manquants. Ces situations sont marquees ; les valeurs
numeriques agregees deviennent alors NaN, jamais zero.

Usage : python src/population/32_students.py
        python src/population/32_students.py --estimate-age-sex
        python src/population/32_students.py --cog-csv chemin/vers/v_commune_2026.csv
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path
from urllib.request import urlretrieve

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
MOB = ROOT / 'data/processed/mobilite/consolide/mobilite_consolidee_2022_2025.csv'
RES = ROOT / 'data/processed/population'
OUT = ROOT / 'data/processed/population'
COG = ROOT / 'data/raw/geographie/v_commune_2026.csv'
COG_URL = 'https://www.insee.fr/fr/statistiques/fichier/8740222/v_commune_2026.csv'
YEARS = (2022, 2023, 2024, 2025)


def normalize_code(v):
    if pd.isna(v):
        return ''
    s = str(v).strip().upper()
    return s.zfill(5) if s.isdigit() and len(s) <= 5 else s


def read_csv(path):
    if not path.is_file():
        raise FileNotFoundError(f'Fichier absent : {path}')
    return pd.read_csv(path, sep=';', encoding='utf-8-sig',
                       dtype={'geocode': 'string'}, low_memory=False)


def get_cog(path):
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        print(f'[COG] Telechargement officiel INSEE 2026 : {COG_URL}')
        try:
            urlretrieve(COG_URL, path)
        except Exception as exc:
            path.unlink(missing_ok=True)
            raise RuntimeError(
                'Telechargement COG impossible. Telecharge manuellement :\n'
                f'  {COG_URL}\n'
                f'Et enregistre-le dans : {path}'
            ) from exc
    cog = pd.read_csv(path, sep=None, engine='python', encoding='utf-8-sig', dtype=str)
    cog.columns = [str(c).strip().upper() for c in cog.columns]
    needed = {'TYPECOM', 'COM', 'DEP', 'REG'}
    if missing := needed - set(cog.columns):
        raise ValueError(f'COG incomplet : colonnes absentes {sorted(missing)}')
    cog = cog[cog['TYPECOM'].str.strip().eq('COM')].copy()
    cog['geocode'] = cog['COM'].map(normalize_code)
    for key in ['DEP', 'REG']:
        cog[key] = cog[key].str.strip().str.upper()
    cog = cog[['geocode', 'DEP', 'REG']].drop_duplicates()
    if cog['geocode'].duplicated().any():
        raise ValueError('COG : codes communaux en doublon')
    # Perimetre CalcCAFE : France metropolitaine seulement
    cog = cog[~cog['DEP'].str.match(r'97[1-6]|98\d', na=False)].copy()
    if cog[['DEP', 'REG']].isna().any().any():
        raise ValueError('COG : departement ou region absent')
    return cog


def make_totals(mob):
    required = {'geocode', 'admin_level', 'year', 'students_residence',
                'students_destination', 'source_year', 'data_status'}
    if missing := required - set(mob.columns):
        raise ValueError(f'Colonnes mobilite manquantes : {sorted(missing)}')
    mob = mob.copy()
    mob['geocode'] = mob['geocode'].map(normalize_code)
    mob['year'] = pd.to_numeric(mob['year'], errors='raise').astype(int)
    mob = mob.loc[mob.admin_level.eq('COM') & mob.year.isin(YEARS)].copy()
    for key in ('students_residence', 'students_destination'):
        mob[key] = pd.to_numeric(mob[key], errors='coerce')
        if mob[key].lt(0).any():
            raise ValueError(f'{key}: effectifs negatifs')
    if mob.duplicated(['year', 'geocode']).any():
        raise ValueError('Doublon commune/annee dans les mobilites')
    mob = mob.rename(columns={
        'students_residence': 'students_residence_total',
        'students_destination': 'students_destination_total',
    })
    mob['indicator_scope'] = 'RECENSEMENT_MOBILITE_DOMICILE_ETUDE'
    cols = ['geocode', 'admin_level', 'year', 'students_residence_total',
            'students_destination_total', 'source_year', 'data_status', 'indicator_scope']
    return mob[cols].sort_values(['year', 'geocode']).reset_index(drop=True)


def aggregate_geography(totals, cog):
    """Ne jamais fabriquer des totaux complets a partir de sources partielles."""
    joined = totals.merge(cog, on='geocode', how='left', validate='many_to_one', indicator=True)
    unknown = joined.loc[joined['_merge'].eq('left_only'), totals.columns].copy()
    matched = joined.loc[joined['_merge'].eq('both')].copy()

    records = []
    checks = []
    for year in YEARS:
        all_y = joined[joined['year'].eq(year)]
        known_y = matched[matched['year'].eq(year)]
        missed_rows = all_y.loc[all_y['_merge'].eq('left_only')].copy()
        # La plupart des anciens codes communaux conservent le prefixe DEP.
        # On ne les additionne PAS ; on signale seulement les zones touchees.
        dep_to_reg = cog[['DEP', 'REG']].drop_duplicates().set_index('DEP')['REG'].to_dict()
        missing_deps = set()
        unknown_scope = 0
        for code in missed_rows['geocode']:
            prefix = code[:3] if code.startswith(('97', '98')) else code[:2]
            if prefix in dep_to_reg:
                missing_deps.add(prefix)
            else:
                unknown_scope += 1
        missing_regs = {dep_to_reg[d] for d in missing_deps}
        for level, field in [('DEP', 'DEP'), ('REG', 'REG')]:
            grouped = known_y.groupby(field, dropna=False, sort=True)
            for geo, part in grouped:
                # Codes non rattaches ne peuvent etre attribues a aucune zone.
                # Pour etre prudent, ces agregats sont MARQUES PARTIELS en cas
                # de codes hors COG, meme si leur commune de rattachement est inconnue.
                incomplete_res = part['students_residence_total'].isna().any()
                incomplete_dest = part['students_destination_total'].isna().any()
                affected = (str(geo) in (missing_deps if level == 'DEP' else missing_regs))
                incomplete = bool(affected or unknown_scope or incomplete_res or incomplete_dest)
                status_source = part['data_status'].dropna().unique().tolist()
                sources = part['source_year'].dropna().astype(str).unique().tolist()
                if len(status_source) != 1 or len(sources) != 1:
                    raise ValueError(f'Metadata incoherentes pour {year}/{level}/{geo}')
                res = part['students_residence_total'].sum(min_count=1)
                dest = part['students_destination_total'].sum(min_count=1)
                records.append({
                    'geocode': str(geo), 'admin_level': level, 'year': year,
                    'students_residence_total': float('nan') if incomplete else res,
                    'students_destination_total': float('nan') if incomplete else dest,
                    'source_year': sources[0],
                    'data_status': status_source[0] + ('_AGREGAT_INCOMPLET' if incomplete else '_AGREGAT_CALCULE'),
                    'indicator_scope': 'SOMME_COMMUNES_COG2026_NON_OBSERVE_DIRECT',
                })
                checks.append({
                    'year': year, 'admin_level': level, 'geocode': geo,
                    'communes_rattachees': len(part),
                    'codes_hors_cog_annee': int(len(missed_rows)),
                    'codes_hors_cog_rattaches_a_ce_niveau': int(missed_rows['geocode'].map(
                        lambda c: (c[:3] if c.startswith(('97', '98')) else c[:2]) == str(geo)
                        if level == 'DEP' else
                        dep_to_reg.get(c[:3] if c.startswith(('97', '98')) else c[:2]) == str(geo)
                    ).sum()),
                    'communes_residence_manquante': int(part['students_residence_total'].isna().sum()),
                    'communes_destination_manquante': int(part['students_destination_total'].isna().sum()),
                    'aggregation_status': 'INCOMPLET' if incomplete else 'COMPLET',
                })
    aggs = pd.DataFrame(records, columns=totals.columns)
    combined = pd.concat([totals, aggs], ignore_index=True)
    combined = combined.sort_values(['year', 'admin_level', 'geocode']).reset_index(drop=True)
    return combined, unknown, pd.DataFrame(checks)


def estimate_age_sex(totals, residents_dir):
    """Ventilation exploratoire et NON VALIDEE, sur communes uniquement."""
    age_order = ['toddler', 'kid', 'teenagers', 'young_adults', 'adults', 'seniors']
    all_residents = []
    for year in YEARS:
        path = residents_dir / str(year) / f'residents_{year}.csv'
        d = read_csv(path)
        cols = {'geocode', 'admin_level', 'year', 'age_group', 'sex', 'residents'}
        if missing := cols - set(d.columns):
            raise ValueError(f'Colonnes residents absentes de {path} : {sorted(missing)}')
        d = d.loc[d.admin_level.eq('COM') & d.year.eq(year)].copy()
        d['geocode'] = d['geocode'].map(normalize_code)
        d['residents'] = pd.to_numeric(d.residents, errors='coerce')
        if d['residents'].lt(0).any():
            raise ValueError(f'Residents negatifs pour {year}')
        d['sex'] = d['sex'].astype('string').str.strip().str.lower().map({
            'm': 'male', 'f': 'female', 'male': 'male', 'female': 'female',
            'homme': 'male', 'femme': 'female',
        })
        d = d.loc[d.age_group.isin(age_order) & d.sex.isin(['male', 'female'])].copy()
        if d.empty:
            raise ValueError(f'Aucune ligne residents exploitable pour {year}')
        if d.duplicated(['geocode', 'year', 'age_group', 'sex']).any():
            raise ValueError(f'Doublons residents : {year}')
        all_residents.append(d[['geocode', 'year', 'age_group', 'sex', 'residents']])
    residents = pd.concat(all_residents, ignore_index=True)
    ref = totals[['geocode', 'year', 'students_residence_total', 'source_year', 'data_status']]
    result = residents.merge(ref, on=['geocode', 'year'], how='left', validate='many_to_one')
    denominator = result.groupby(['geocode', 'year'])['residents'].transform('sum', min_count=1)
    result['students'] = result['students_residence_total'] * result['residents'] / denominator
    result.loc[denominator.le(0), 'students'] = float('nan')
    result['admin_level'] = 'COM'
    result['allocation_method'] = 'POIDS_RESIDENTS_TOUS_AGES_NON_VALIDE'
    result['data_status'] = result['data_status'].fillna('SOURCE_MANQUANTE').astype(str) + '_ESTIME_NON_VALIDE'
    cols = ['geocode', 'admin_level', 'year', 'age_group', 'sex', 'students',
            'source_year', 'data_status', 'allocation_method']
    result = result[cols].sort_values(['year', 'geocode', 'age_group', 'sex'])
    check = result.groupby(['geocode', 'year'], dropna=False)['students'].sum(min_count=1).reset_index()
    expected = ref.rename(columns={'students_residence_total': 'target'})
    check = check.merge(expected, on=['geocode', 'year'], how='left', validate='one_to_one')
    good = check[['students', 'target']].notna().all(axis=1)
    if good.any():
        diff = (check.loc[good, 'students'] - check.loc[good, 'target']).abs().max()
        if diff > 0.001:
            raise ValueError(f'Erreur de conservation : {diff}')
    return result


def save(df, path):
    df.to_csv(path, sep=';', index=False, encoding='utf-8-sig', float_format='%.5f')
    print(f'[OK] {len(df):,} lignes : {path}')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--estimate-age-sex', action='store_true')
    p.add_argument('--mobility-csv', type=Path, default=MOB)
    p.add_argument('--residents-dir', type=Path, default=RES)
    p.add_argument('--output-dir', type=Path, default=OUT)
    p.add_argument('--cog-csv', type=Path, default=COG)
    args = p.parse_args()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    totals = make_totals(read_csv(args.mobility_csv))
    cog = get_cog(args.cog_csv)
    combined, unknown, checks = aggregate_geography(totals, cog)

    save(totals, args.output_dir / 'students_totaux_2022_2025.csv')
    save(combined, args.output_dir / 'students_totaux_COM_DEP_REG_2022_2025.csv')
    save(unknown, args.output_dir / 'students_codes_hors_cog_2026.csv')
    save(checks, args.output_dir / 'students_controles_geographiques_2022_2025.csv')
    print('Couverture COM :', totals.groupby('year').size().to_dict())
    print('Codes hors COG par annee :', unknown.groupby('year').size().to_dict())
    print('ATTENTION : agregats DEP/REG incomplets = valeurs VIDES, non zeros.')
    if args.estimate_age_sex:
        detailed = estimate_age_sex(totals, args.residents_dir)
        save(detailed, args.output_dir / 'students_age_sexe_ESTIME_2022_2025.csv')
        print('[ATTENTION] Ventilation age/sexe exploratoire NON VALIDEE.')
    print('[NOTE] Les niveaux COM/DEP/REG sont des vues distinctes ; ne pas les additionner.')


if __name__ == '__main__':
    main()
