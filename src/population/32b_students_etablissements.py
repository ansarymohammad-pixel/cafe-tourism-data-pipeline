#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CalcCAFE — effectifs au LIEU D'ETUDES (etablissements scolaires / ESR).

Sources: API Opendatasoft du MEN et du MESR (datasets cites dans gistools/education.py).
Aucune distribution par age ou sexe n'est inventee pour les ecoles.
Les effectifs ne sont PAS ceux des etudiants residant dans la commune.

Exemples:
  python src/population/32b_students_etablissements.py --years 2022 2023
  python src/population/32b_students_etablissements.py --years 2022 --refresh
  python src/population/32b_students_etablissements.py --years 2022 --offline

Dependances: python -m pip install pandas requests
"""
from __future__ import annotations

import argparse
import io
import json
import re
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / 'data' / 'raw' / 'population' / 'education_etablissements'
OUT = ROOT / 'data' / 'processed' / 'population'

PORTALS = {
    'men': 'https://data.education.gouv.fr',
    'esr': 'https://data.enseignementsup-recherche.gouv.fr',
}
DATASETS = {
    'annuaire': ('men', 'fr-en-annuaire-education'),
    'primaire': ('men', 'fr-en-ecoles-effectifs-nb_classes'),
    'college': ('men', 'fr-en-college-effectifs-niveau-sexe-lv'),
    'lycee_gt': ('men', 'fr-en-lycee_gt-effectifs-niveau-sexe-lv'),
    'lycee_pro': ('men', 'fr-en-lycee_pro-effectifs-niveau-sexe-lv'),
    'esr': ('esr', 'fr-esr-atlas_regional-effectifs-d-etudiants-inscrits-detail_etablissements'),
}


def clean_columns(df):
    df = df.copy()
    df.columns = [str(x).strip().lower() for x in df.columns]
    return df


def first_column(df, *names):
    return next((name for name in names if name in df.columns), None)


def as_number(series):
    return pd.to_numeric(series.astype('string').str.strip().str.replace(',', '.', regex=False), errors='coerce')


def normal_geo(value):
    if pd.isna(value):
        return pd.NA
    code = str(value).strip().upper()
    if not code:
        return pd.NA
    if re.fullmatch(r'\d{1,5}', code):
        return code.zfill(5)
    if re.fullmatch(r'2[AB]\d{3}', code):
        return code
    return pd.NA


def normal_uai(value):
    return '' if pd.isna(value) else str(value).strip().upper()


def export_csv(key, year, cache, refresh=False, offline=False):
    portal, dataset = DATASETS[key]
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / f'{key}_{"reference" if year is None else year}.csv'
    if target.exists() and not refresh:
        print(f'[CACHE] {target.name}')
    else:
        if offline:
            raise FileNotFoundError(f'Cache absent en mode --offline : {target}')
        url = (f'{PORTALS[portal]}/api/explore/v2.1/catalog/datasets/'
               f'{dataset}/exports/csv')
        params = {'delimiter': ';', 'with_bom': 'true'}
        if key == 'annuaire':
            params['refine'] = 'etat:OUVERT'
        elif key == 'esr':
            params['refine'] = f'rentree:{year}'
        else:
            params['refine'] = f'rentree_scolaire:{year}'
        print(f'[TELECHARGEMENT] {key} {year if year is not None else "annuaire"}')
        try:
            with requests.get(url, params=params, timeout=(20, 180), stream=True) as resp:
                resp.raise_for_status()
                temp = target.with_suffix('.tmp')
                with temp.open('wb') as f:
                    for chunk in resp.iter_content(1024 * 1024):
                        if chunk:
                            f.write(chunk)
                temp.replace(target)
        except requests.RequestException as exc:
            raise RuntimeError(f'Echec telechargement {key} pour {year}: {exc}') from exc
    try:
        df = pd.read_csv(target, sep=None, engine='python', encoding='utf-8-sig', dtype=str)
    except (ValueError, pd.errors.ParserError) as exc:
        raise ValueError(f'CSV illisible: {target}: {exc}') from exc
    return clean_columns(df)


def single_count_by_uai(df, id_options, count_options, context):
    id_col = first_column(df, *id_options)
    val_col = first_column(df, *count_options)
    if id_col is None or val_col is None:
        raise ValueError(f'{context}: colonnes requises non trouvees. Colonnes : {list(df.columns)}')
    tmp = pd.DataFrame({'uai': df[id_col].map(normal_uai), 'students': as_number(df[val_col])})
    tmp = tmp.loc[tmp.uai.ne('') & tmp.students.notna()].copy()
    if (tmp.students < 0).any():
        raise ValueError(f'{context}: effectif negatif')
    # Certains jeux sont deja des totaux par UAI; ne surtout pas additionner des duplications.
    grouped = tmp.groupby('uai', as_index=False).agg(
        students=('students', 'first'),
        min_students=('students', 'min'),
        max_students=('students', 'max'),
        occurrences=('students', 'size'),
    )
    conflicts = grouped.loc[grouped.min_students.ne(grouped.max_students)]
    if not conflicts.empty:
        raise ValueError(
            f'{context}: {len(conflicts)} UAI avec plusieurs effectifs differents. '
            'Il faut identifier la dimension de niveau/sexe avant toute aggregation. '
            f'Exemples: {conflicts.uai.head(5).tolist()}'
        )
    return grouped[['uai', 'students']]


def school_level(row):
    # Niveau d'etablissement (non pas age exact des eleves).
    maternelle = str(row.get('ecole_maternelle', '')).strip().lower() in {'1', 'true', 'oui'}
    elementaire = str(row.get('ecole_elementaire', '')).strip().lower() in {'1', 'true', 'oui'}
    typ = str(row.get('type_etablissement', '')).lower()
    if maternelle and elementaire:
        return 'primary_mixed'
    if maternelle:
        return 'kindergarten'
    if elementaire:
        return 'elementary'
    if 'collège' in typ or 'college' in typ:
        return 'middle_school'
    if 'lycée' in typ or 'lycee' in typ:
        return 'high_school'
    return 'other'


def build_school_reference(annuaire):
    uai = first_column(annuaire, 'identifiant_de_l_etablissement', 'numero_uai', 'uai')
    geo = first_column(annuaire, 'code_commune', 'com_code')
    if not uai or not geo:
        raise ValueError(f'Annuaire: pas de colonnes UAI et commune. {list(annuaire.columns)}')
    ref = annuaire.copy()
    ref['uai'] = ref[uai].map(normal_uai)
    ref['geocode'] = ref[geo].map(normal_geo)
    ref['education_level'] = ref.apply(school_level, axis=1)
    ref = ref.loc[ref.uai.ne('')].copy()
    bad = ref.groupby('uai').geocode.nunique(dropna=False)
    if (bad > 1).any():
        raise ValueError('Annuaire: plusieurs communes pour le meme UAI')
    return ref.drop_duplicates('uai')[['uai', 'geocode', 'education_level']]


def school_rows(annuaire, sources, year):
    ids = {
        'primaire': (('numero_ecole',), ('nombre_total_eleves',)),
        'college': (('numero_college',), ('nombre_eleves_total',)),
        'lycee_gt': (('numero_lycee',), ('nombre_d_eleves',)),
        'lycee_pro': (('numero_lycee',), ('nombre_d_eleves',)),
    }
    ref = build_school_reference(annuaire)
    frames = []
    for key, df in sources.items():
        idnames, values = ids[key]
        if df.empty:
            print(f'[ABSENT] {key} {year}: aucune ligne pour ce millesime')
            continue
        counts = single_count_by_uai(df, idnames, values, f'{key} {year}')
        counts['source_dataset'] = key
        frames.append(counts)
    if not frames:
        return pd.DataFrame()
    combined = pd.concat(frames, ignore_index=True)
    # Un meme lycee peut apparaitre dans deux sources; l'isoler, pas le sommer.
    duplicate = combined.loc[combined.duplicated('uai', keep=False)].copy()
    # Ne pas choisir arbitrairement une source ni sommer les UAI communs :
    # les effectifs des filieres GT et PRO peuvent etre distincts ou se recouper.
    # Ils sont conserves dans un fichier de diagnostic et exclus des totaux
    # provisoires jusqu'a validation des perimetres statistiques.
    if not duplicate.empty:
        print(f'[CHEVAUCHEMENT] {year}: {duplicate.uai.nunique()} UAI dans plusieurs sources; '
              f'{len(duplicate)} lignes isolees pour controle (sans double comptage)')
    safe = combined.loc[~combined.uai.isin(duplicate.uai)].copy()
    merged = safe.merge(ref, on='uai', how='left', validate='one_to_one', indicator=True)
    unmatched = merged.loc[merged['geocode'].isna()]
    if not unmatched.empty:
        print(f'[COUVERTURE] {year}: {len(unmatched)} UAI sans commune, effectifs exclus des totaux')
    matched = merged.loc[merged['geocode'].notna()].copy()
    matched['year'] = year
    matched['source_year'] = year
    matched['sex'] = 'ALL'  # pas de sexe individuel fiable dans get_school_data
    matched['population_basis'] = 'LIEU_ETUDES'
    matched['data_status'] = 'OBSERVE_EFFECTIFS_ETABLISSEMENT'
    matched['geo_reference_status'] = 'ANNUAIRE_ACTUEL_NON_HISTORIQUE'
    matched['source_system'] = 'MEN'
    return matched, unmatched, duplicate


def esr_rows(df, year):
    if df.empty:
        print(f'[ABSENT] esr {year}: aucune ligne pour ce millesime')
        return pd.DataFrame()
    geo = first_column(df, 'com_code', 'geocode', 'code_commune')
    count = first_column(df, 'effectifhdccpge')
    female = first_column(df, 'dont_femmes')
    male = first_column(df, 'dont_hommes')
    if geo is None or count is None:
        raise ValueError(f'ESR {year}: geocode/effectifhdccpge absents: {list(df.columns)}')
    base = pd.DataFrame({'geocode': df[geo].map(normal_geo), 'total': as_number(df[count])})
    if female and male:
        base['F'] = as_number(df[female]); base['M'] = as_number(df[male])
    else:
        base['F'] = pd.NA; base['M'] = pd.NA
    if base.total.lt(0).any():
        raise ValueError(f'ESR {year}: effectifs negatifs')
    base['remainder'] = base['total'] - base[['F', 'M']].sum(axis=1, min_count=2)
    if base.remainder.lt(0).any():
        raise ValueError(f'ESR {year}: hommes + femmes superieurs au total')
    frames = []
    if female and male:
        for sex in ('F', 'M'):
            piece = base[['geocode', sex]].rename(columns={sex:'students'})
            piece['sex'] = sex
            frames.append(piece)
        remainder = base[['geocode', 'remainder']].rename(columns={'remainder': 'students'})
        remainder['sex'] = 'UNKNOWN'
        frames.append(remainder.loc[remainder.students.gt(0)])
    else:
        piece = base[['geocode', 'total']].rename(columns={'total':'students'})
        piece['sex'] = 'ALL'
        frames.append(piece)
    out = pd.concat(frames, ignore_index=True)
    out = out.loc[out.geocode.notna() & out.students.notna()].copy()
    out['year'] = year; out['source_year'] = year
    out['education_level'] = 'higher_education'
    out['source_dataset'] = 'esr'
    out['population_basis'] = 'LIEU_ETUDES'
    out['data_status'] = 'OBSERVE_EFFECTIFS_ETABLISSEMENT_A_VERIFIER_AGREGEABILITE'
    out['geo_reference_status'] = 'SOURCE_ESR'
    out['source_system'] = 'MESR'
    out['uai'] = pd.NA
    return out


def run(years, raw, output, refresh=False, offline=False, no_schools=False, no_esr=False):
    results = []; missing = []; school_unmatched = []; overlaps = []
    annuaire = None
    if not no_schools:
        annuaire = export_csv('annuaire', None, raw, refresh, offline)
    for year in years:
        if not no_schools:
            school_sources = {}
            for dataset in ('primaire', 'college', 'lycee_gt', 'lycee_pro'):
                school_sources[dataset] = export_csv(dataset, year, raw, refresh, offline)
            schools = school_rows(annuaire, school_sources, year)
            if isinstance(schools, tuple):
                rows, rejected, duplicate = schools
                results.append(rows)
                if not duplicate.empty:
                    duplicate['year'] = year
                    overlaps.append(duplicate[['year','uai','source_dataset','students']])
                if not rejected.empty:
                    rejected['year'] = year
                    school_unmatched.append(rejected[['uai', 'students', 'source_dataset', 'year']])
            else:
                missing.append({'year':year,'dataset':'school','status':'SANS_LIGNES'})
        if not no_esr:
            frame = esr_rows(export_csv('esr', year, raw, refresh, offline), year)
            if frame.empty:
                missing.append({'year':year,'dataset':'esr','status':'SANS_LIGNES'})
            else:
                results.append(frame)
    if not results:
        raise ValueError('Aucune donnee disponible dans les millesimes demandes')
    full = pd.concat(results, ignore_index=True)
    full = full.loc[full.geocode.notna() & full.students.notna()].copy()
    # Source-level detail: établissement scolaire ou enregistrement ESR (pas de split age).
    columns = ['geocode','year','education_level','sex','students','source_system',
               'source_dataset','source_year','population_basis','data_status',
               'geo_reference_status','uai']
    for col in columns:
        if col not in full.columns:
            full[col] = pd.NA
    full = full[columns]
    # Aggregation by source and sex: no mixing of ALL and sex-split in same group.
    dims = ['geocode','year','education_level','sex','source_system','source_dataset',
            'source_year','population_basis','data_status','geo_reference_status']
    sums = full.groupby(dims, dropna=False, as_index=False)['students'].sum(min_count=1)
    output.mkdir(parents=True, exist_ok=True)
    detail = output / 'students_etablissements_detail_2022_2025.csv'
    commune = output / 'students_etablissements_COM_2022_2025.csv'
    QA = output / 'controle_students_etablissements_2022_2025.csv'
    full.to_csv(detail, sep=';', index=False, encoding='utf-8-sig')
    sums.to_csv(commune, sep=';', index=False, encoding='utf-8-sig')
    qa = sums.groupby(['year','source_system','source_dataset'], dropna=False).agg(
        communes=('geocode','nunique'), rows=('geocode','size'),
        effectifs=('students','sum')
    ).reset_index()
    qa.to_csv(QA, sep=';', index=False, encoding='utf-8-sig')
    missing_path = output / 'students_etablissements_sources_absentes.csv'
    pd.DataFrame(missing, columns=['year','dataset','status']).to_csv(missing_path,sep=';',index=False,encoding='utf-8-sig')
    overlap_path = output / 'students_etablissements_uai_chevauchements.csv'
    (pd.concat(overlaps, ignore_index=True) if overlaps else
     pd.DataFrame(columns=['year', 'uai', 'source_dataset', 'students'])).to_csv(
         overlap_path, sep=';', index=False, encoding='utf-8-sig')
    if overlaps:
        print(f'[A VERIFIER] {sum(x.uai.nunique() for x in overlaps)} UAI-annees chevauchants '
              f'exclus des totaux provisoires : {overlap_path}')
    rejected_path = output / 'students_etablissements_uai_sans_commune.csv'
    pd.concat(school_unmatched,ignore_index=True).to_csv(rejected_path,sep=';',index=False,encoding='utf-8-sig') if school_unmatched else pd.DataFrame(columns=['uai','students','source_dataset','year']).to_csv(rejected_path,sep=';',index=False,encoding='utf-8-sig')
    print(f'[OK] {len(full):,} lignes detail : {detail}')
    print(f'[OK] {len(sums):,} lignes communes : {commune}')
    print(f'[OK] QA : {QA}')
    print(f'[OK] Chevauchements UAI : {overlap_path}')
    print('[ATTENTION] Lieu d\'etudes != lieu de residence; ne pas injecter directement dans students du script 35.')
    print('[ATTENTION] Pas de ventilation d\'age pour les ecoles; geolocalisation via annuaire actuel.')
    print('[ATTENTION] Les UAI communs a plusieurs sources scolaires sont exclus des totaux et traces dans le rapport.')
    print('[ATTENTION] Verifier l\'agregeabilite ESR et la couverture UAI avant tout usage statistique.')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--years', type=int, nargs='+', default=[2022,2023,2024,2025])
    p.add_argument('--raw-dir',type=Path,default=RAW)
    p.add_argument('--output-dir',type=Path,default=OUT)
    p.add_argument('--refresh',action='store_true')
    p.add_argument('--offline',action='store_true')
    p.add_argument('--no-schools',action='store_true')
    p.add_argument('--no-esr',action='store_true')
    args=p.parse_args()
    if args.refresh and args.offline:
        p.error('--refresh et --offline sont incompatibles')
    if args.no_schools and args.no_esr:
        p.error('Les deux sources ne peuvent pas etre desactivees')
    run(args.years,args.raw_dir,args.output_dir,args.refresh,args.offline,args.no_schools,args.no_esr)


if __name__ == '__main__':
    main()
