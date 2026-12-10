"""CalcCAFÉ — ACT1 MELODI, actifs occupés au lieu de résidence, âge et sexe.

Remplace directement src/population/30_population_melodi.py.

Exemples :
  python src/population/30_population_melodi.py --geocodes 01001
  python src/population/30_population_melodi.py --departments 01 26 --levels COM DEP REG
  python src/population/30_population_melodi.py --all --levels COM DEP REG

--all interroge les communes métropolitaines département par département, et
les niveaux DEP et REG séparément. 2024/2025 = copie signalée de 2023.
Pas de données ACT1 observées 2022 dans ce script.

Attention : la géographie MELODI est référencée en 2026 ; vérifier la correspondance
avec le millésime des tables population/mobilité avant une jointure.
"""
from __future__ import annotations

import argparse
import math
import re
import zipfile
import io
from pathlib import Path

import pandas as pd
from pynsee.melodi import get_dataset

DATASET = "DS_RP_TD_ACTIVITE_AGED_PRINC"
ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT = ROOT / "data/processed/population/actifs_occ_melodi_2023_2025.csv"
FINAL_OUTPUT = ROOT / "data/processed/population/actifs_occ_2022_2025.csv"
DEFAULT_ZIP_2022 = ROOT / "data/raw/population/TD_ACT1_2022_csv.zip"
AGES = {
    **{f"Y{i}": ("teenagers" if i <= 17 else "young_adults" if i <= 24 else "adults")
       for i in range(15, 65)},
    "Y_GE65": "seniors",
}
SEXES = {"M": "male", "F": "female"}
COLUMNS = ["geocode", "admin_level", "year", "age_group", "sex",
           "workforce_residence", "source_year", "data_status"]
# Départements de France métropolitaine (hors 20, remplacé par 2A/2B).
METRO_DEPARTMENTS = tuple(
    f"{i:02d}" for i in range(1, 96) if i != 20
) + ("2A", "2B")
METRO_REGIONS = {"11", "24", "27", "28", "32", "44", "52", "53", "75", "76", "84", "93", "94"}


def normalize_geo(value):
    """Ex: 2026-COM-01001 -> ('COM','01001'); 2026-REG-84 -> ('REG','84')."""
    item = str(value).strip().upper()
    m = re.fullmatch(r"\d{4}-(COM|DEP|REG)-([0-9A-Z]+)", item)
    if not m:
        raise ValueError(f"Identifiant géographique inattendu : {value!r}")
    level, code = m.groups()
    if level == "COM":
        if not re.fullmatch(r"\d{5}|2[AB]\d{3}", code):
            raise ValueError(f"Code communal inattendu : {value!r}")
    elif level == "DEP":
        if not re.fullmatch(r"\d{2,3}|2[AB]", code):
            raise ValueError(f"Département inattendu : {value!r}")
    elif not re.fullmatch(r"\d{2}", code):
        raise ValueError(f"Région inattendue : {value!r}")
    return level, code


def normalize_code(value):
    """Pour l'option --geocodes : 1001, 01001, 2A004 acceptés."""
    text = str(value).strip().upper()
    if text.isdigit() and len(text) <= 5:
        text = text.zfill(5)
    if not re.fullmatch(r"\d{5}|2[AB]\d{3}", text):
        raise ValueError(f"Code commune incorrect : {value!r}")
    return text


def fetch(g_filter, sex):
    # Demander séparément M et F limite la taille de chaque réponse API.
    return get_dataset(
        DATASET, language="fr", GEO=g_filter,
        TIME_PERIOD="2023", EMPSTA_ENQ="1", SEX=sex, silent=True
    )


def transform(raw, expected_level, label):
    """Ne garder que les âges disjoints et la population effectivement occupée."""
    if raw is None or raw.empty:
        raise ValueError(f"{label}: aucune observation renvoyée par MELODI")
    required = {"GEO", "SEX", "AGE", "EMPSTA_ENQ", "TIME_PERIOD"}
    if not required.issubset(raw.columns):
        raise ValueError(f"{label}: colonnes absentes : {required - set(raw.columns)}")
    val_col = "OBS_VALUE_NIVEAU" if "OBS_VALUE_NIVEAU" in raw.columns else "OBS_VALUE"
    if val_col not in raw.columns:
        raise ValueError(f"{label}: colonne des effectifs absente")

    df = raw.copy()
    for key in required:
        df[key] = df[key].astype(str).str.strip().str.upper()
    df = df.loc[
        (df.TIME_PERIOD == "2023") &
        (df.EMPSTA_ENQ == "1") &
        df.SEX.isin(SEXES) &
        df.AGE.isin(AGES)
    ].copy()
    if "OBS_STATUS" in df.columns:
        df = df.loc[df.OBS_STATUS.astype(str).str.upper().eq("A")]
    if df.empty:
        raise ValueError(f"{label}: aucune observation après filtrage ACT1")

    geo = df["GEO"].map(normalize_geo)
    df["admin_level"] = geo.map(lambda x: x[0])
    df["geocode"] = geo.map(lambda x: x[1])
    if not df.admin_level.eq(expected_level).all():
        raise ValueError(f"{label}: la réponse contient un niveau différent de {expected_level}")

    df[val_col] = pd.to_numeric(df[val_col], errors="coerce")
    if df[val_col].isna().any() or not df[val_col].map(math.isfinite).all() or df[val_col].lt(0).any():
        raise ValueError(f"{label}: données manquantes/non finies/négatives ; aucune imputation automatique")
    keys = ["geocode", "admin_level", "SEX", "AGE"]
    duplicates = df.duplicated(keys)
    if duplicates.any():
        raise ValueError(f"{label}: doublons âge/sexe/territoire : {df.loc[duplicates, keys].head().to_dict('records')}")

    # N'utiliser ni Y_GE15 ni SEX=_T : additionner ces totaux doublerait les effectifs.
    df["age_group"] = df.AGE.map(AGES)
    df["sex"] = df.SEX.map(SEXES)
    result = (df.groupby(["geocode", "admin_level", "age_group", "sex"], as_index=False)[val_col]
                .sum().rename(columns={val_col: "workforce_residence"}))

    # Une répartition incomplète doit être signalée ; ne pas inventer des zéros.
    received = df.groupby("geocode").size()
    incomplete = received[received < len(AGES) * len(SEXES)]
    if len(incomplete):
        raise ValueError(
            f"{label}: {len(incomplete)} territoires sans toutes les classes âge/sexe ; "
            f"exemples : {incomplete.head().to_dict()}"
        )
    result["year"] = 2023
    result["source_year"] = 2023
    result["data_status"] = "OBSERVE"
    return result[COLUMNS]


def fetch_transform(g_filter, level, title):
    print(f"[MELODI] {title} ({g_filter})", flush=True)
    chunks = [fetch(g_filter, sex) for sex in SEXES]
    result = transform(pd.concat(chunks, ignore_index=True), level, title)
    print(f"[OK] {title}: {result.geocode.nunique():,} territoires", flush=True)
    return result


def build_observed(args):
    frames = []
    if args.geocodes:
        for code in dict.fromkeys(map(normalize_code, args.geocodes)):
            frames.append(fetch_transform(f"COM-{code}", "COM", f"commune {code}"))
    else:
        if "COM" in args.levels:
            departments = METRO_DEPARTMENTS if args.all else args.departments
            if not departments:
                raise ValueError("Préciser --all ou --departments pour les communes")
            for dep in departments:
                dep = dep.upper()
                if dep not in METRO_DEPARTMENTS:
                    raise ValueError(f"Département métropolitain inconnu : {dep}")
                # Sélecteur hiérarchique MELODI : toutes les communes du département.
                frame = fetch_transform(f"DEP-{dep}*COM", "COM", f"communes du {dep}")
                frames.append(frame)
        if "DEP" in args.levels:
            dep = fetch_transform("DEP", "DEP", "tous départements")
            dep = dep[dep.geocode.isin(METRO_DEPARTMENTS)]
            if not args.all and args.departments:
                dep = dep[dep.geocode.isin([d.upper() for d in args.departments])]
            frames.append(dep)
        if "REG" in args.levels:
            reg = fetch_transform("REG", "REG", "toutes régions")
            reg = reg[reg.geocode.isin(METRO_REGIONS)]
            # Les régions restent nationales même si --departments est restreint.
            frames.append(reg)
    if not frames:
        raise ValueError("Aucune donnée demandée")
    observed = pd.concat(frames, ignore_index=True)
    keys = ["geocode", "admin_level", "year", "age_group", "sex"]
    if observed.duplicated(keys).any():
        raise ValueError("Doublons après assemblage des territoires")
    return observed



# 2022 : télécharger l'archive officielle ACT1, puis ne traiter que 2022.
# On laisse l'extraction 2023-2025 déjà effectuée intacte.
# Source : https://www.insee.fr/fr/statistiques/8581605
REGION_DEPS = {
    "11": "75 77 78 91 92 93 94 95",
    "24": "18 28 36 37 41 45",
    "27": "21 25 39 58 70 71 89 90",
    "28": "14 27 50 61 76",
    "32": "02 59 60 62 80",
    "44": "08 10 51 52 54 55 57 67 68 88",
    "52": "44 49 53 72 85",
    "53": "22 29 35 56",
    "75": "16 17 19 23 24 33 40 47 64 79 86 87",
    "76": "09 11 12 30 31 32 34 46 48 65 66 81 82",
    "84": "01 03 07 15 26 38 42 43 63 69 73 74",
    "93": "04 05 06 13 83 84",
    "94": "2A 2B",
}
DEP_TO_REGION = {d: r for r, deps in REGION_DEPS.items() for d in deps.split()}


def _geo_2022(code):
    code = str(code).strip().upper()
    if re.fullmatch(r"[0-9]{1,5}", code):
        code = code.zfill(5)
    if not re.fullmatch(r"[0-9]{5}|2[AB][0-9]{3}", code):
        return None
    dep = code[:2]
    if dep not in DEP_TO_REGION:
        return None
    return code


def _age_2022(x):
    x = str(x).strip().upper()
    if x in {"065", "65", "Y_GE65", "Y65", "65P", "65_ET_PLUS"}:
        return "seniors"
    m = re.fullmatch(r"(?:Y)?0*([0-9]{2})", x)
    if not m:
        return None
    n = int(m.group(1))
    if n < 15:
        return None
    if n <= 17:
        return "teenagers"
    if n <= 24:
        return "young_adults"
    if n <= 64:
        return "adults"
    return "seniors"


def _sex_2022(x):
    return {"1":"male", "2":"female", "M":"male", "F":"female"}.get(str(x).strip().upper())


def _employment_2022(x):
    return str(x).strip().upper() in {"11", "1"}


def _read_act1_2022_zip(zip_path):
    if not zip_path.is_file():
        raise FileNotFoundError(f"Archive ACT1 2022 absente : {zip_path}")
    with zipfile.ZipFile(zip_path) as z:
        candidates = [x for x in z.namelist() if x.lower().endswith('.csv') and not x.startswith('__MACOSX/')]
        if not candidates:
            raise ValueError(f"Aucun CSV dans {zip_path}")
        # Priorité au tableau ACT1, éviter les métadonnées jointes.
        candidates.sort(key=lambda x: (not ('act1' in x.lower()), len(x)))
        target = candidates[0]
        print(f"[2022] Lecture de {target} dans l'archive INSEE")
        with z.open(target) as f:
            head = f.read(20000)
        encoding = 'utf-8-sig' if not head.startswith(b'\xff\xfe') else 'utf-16'
        decoded = head.decode(encoding, errors='replace')
        sep = ';' if decoded.splitlines()[0].count(';') >= decoded.splitlines()[0].count(',') else ','
        with z.open(target) as f:
            # pandas lit directement le flux compressé, sans décompresser sur le disque.
            table = pd.read_csv(f, sep=sep, dtype=str, encoding=encoding, low_memory=False)
    table.columns = table.columns.astype(str).str.strip().str.upper()
    print(f"[2022] Colonnes : {list(table.columns[:20])}, {len(table.columns)} au total")
    return table


def import_2022(zip_path):
    """Transformer ACT1 2022 en classes CalcCAFÉ, COM puis DEP/REG par agrégation.

    Format long : NIVGEO,CODGEO,SEXE,AGED65,TACTR_2,NB.
    Format large : colonnes croisées combinant ces trois dimensions.
    Toute structure non reconnue déclenche une erreur (aucune estimation silencieuse).
    """
    df = _read_act1_2022_zip(zip_path)
    code_col = next((c for c in ('CODGEO','GEO','COM') if c in df), None)
    if code_col is None:
        raise ValueError(f"2022 : code communal absent. Colonnes : {list(df.columns[:30])}")
    if 'NIVGEO' in df:
        df = df[df.NIVGEO.astype(str).str.upper().eq('COM')]
    df['geocode'] = df[code_col].map(_geo_2022)
    df = df.dropna(subset=['geocode']).copy()  # métropole uniquement

    age_col = next((c for c in ('AGED65','AGE','AGED') if c in df), None)
    sex_col = next((c for c in ('SEXE','SEX') if c in df), None)
    status_col = next((c for c in ('TACTR_2','EMPSTA_ENQ','TACTR') if c in df), None)
    number_col = next((c for c in ('NB','OBS_VALUE','OBS_VALUE_NIVEAU','VALEUR') if c in df), None)

    if all((age_col, sex_col, status_col, number_col)):
        data = df.loc[df[status_col].map(_employment_2022), ['geocode',age_col,sex_col,number_col]].copy()
        data['age_group'] = data[age_col].map(_age_2022)
        data['sex'] = data[sex_col].map(_sex_2022)
        data['workforce_residence'] = pd.to_numeric(data[number_col].str.replace(',','.',regex=False), errors='coerce')
        data = data.dropna(subset=['age_group','sex'])
    else:
        # Certaines versions du CSV ACT1 sont au format large : les dimensions
        # apparaissent dans le nom des colonnes et chaque ligne est une commune.
        pieces = []
        for col in df.columns:
            if col in {'geocode',code_col, 'NIVGEO','LIBGEO'}:
                continue
            # Détecter les combinaisons sexe / âge détaillé / ACTOCC dans l'entête.
            # Si l'entête est obscur, le script échoue explicitement pour éviter
            # de fabriquer un fichier 2022 erroné.
            upper = col.upper()
            if not ('11' in upper or 'ACTOCC' in upper):
                continue
            sex_match = re.search(r'(?:^|[_-])(?:SEXE|SEX)([12MF])(?:[_-]|$)',upper)
            age_match = re.search(r'(?:^|[_-])(?:AGED65|AGE)(0?\d{2}|065)(?:[_-]|$)',upper)
            if not (sex_match and age_match):
                continue
            sex = _sex_2022(sex_match.group(1))
            age = _age_2022(age_match.group(1))
            if sex and age:
                part = df[['geocode',col]].copy()
                part['sex'], part['age_group'] = sex, age
                part['workforce_residence'] = pd.to_numeric(part[col].str.replace(',','.', regex=False), errors='coerce')
                pieces.append(part[['geocode','sex','age_group','workforce_residence']])
        if not pieces:
            raise ValueError(
                'Format ACT1 2022 non reconnu automatiquement. '
                f'Entêtes du CSV : {list(df.columns[:35])}. '
                'Ne pas créer de données 2022 avant de confirmer les colonnes.'
            )
        data = pd.concat(pieces, ignore_index=True)

    if data.empty:
        raise ValueError('ACT1 2022 : aucune observation exploitable, vérifier les modalités du CSV')
    if (data['workforce_residence'].dropna() < 0).any():
        raise ValueError('ACT1 2022 : effectifs négatifs dans la source')

    # Une cellule manquante n'est PAS un zéro. Ne pas interrompre toute
    # l'intégration pour quelques observations absentes : les signaler et
    # rendre NULL tout agrégat susceptible d'être incomplet.
    bad = data['workforce_residence'].isna()
    communes_incompletes = set(data.loc[bad, 'geocode'])
    print(f'[2022] Valeurs numériques absentes/non reconnues : {int(bad.sum()):,} '
          f'cellules, {len(communes_incompletes):,} communes concernées')
    if bad.any():
        exemples = data.loc[bad, ['geocode', 'age_group', 'sex']].head(12)
        print('[2022] Premiers cas (aucune imputation à zéro) :')
        print(exemples.to_string(index=False))

    # Des communes comportant des valeurs absentes sont conservées dans la
    # couverture géographique, mais leur chiffre est NULL, pas sous-estimé.
    # Pour les autres, compléter les 8 combinaisons par zéro seulement si
    # les valeurs élémentaires du territoire sont intégralement présentes.
    valid = data.loc[~bad].copy()
    totals = (valid.groupby(['geocode', 'age_group', 'sex'], as_index=False)
              .workforce_residence.sum())
    all_codes = sorted(set(data['geocode']))
    idx = pd.MultiIndex.from_product(
        [all_codes, ['teenagers','young_adults','adults','seniors'], ['male','female']],
        names=['geocode','age_group','sex'])
    commune = totals.set_index(['geocode','age_group','sex']).reindex(idx).reset_index()
    commune['workforce_residence'] = commune['workforce_residence'].fillna(0.0)
    commune['incomplete'] = commune['geocode'].isin(communes_incompletes)
    commune.loc[commune['incomplete'], 'workforce_residence'] = float('nan')

    # Un département / une région avec au moins une commune incomplète doit
    # être marqué incomplet lui aussi; jamais calculer une fausse somme.
    commune['department'] = commune['geocode'].str[:2]
    commune['region'] = commune['department'].map(DEP_TO_REGION)
    if commune['region'].isna().any():
        raise ValueError('Une commune ne correspond à aucune région')

    groups = [commune.assign(admin_level='COM')]
    for level, geo_col in [('DEP','department'), ('REG','region')]:
        agg = (commune.groupby([geo_col,'age_group','sex'], as_index=False)
               .agg(workforce_residence=('workforce_residence', lambda x: x.sum(min_count=1)),
                    incomplete=('incomplete','any'))
               .rename(columns={geo_col: 'geocode'}))
        agg.loc[agg['incomplete'], 'workforce_residence'] = float('nan')
        agg['admin_level'] = level
        groups.append(agg)

    result = pd.concat(groups, ignore_index=True)
    result['year'] = 2022
    result['source_year'] = 2022
    result['data_status'] = result['incomplete'].map(
        {False: 'OBSERVE', True: 'OBSERVE_INCOMPLET'})
    result['workforce_residence'] = result.workforce_residence.round(5)
    result = result[COLUMNS]
    print('[2022] Territoires par niveau :',
          result.groupby('admin_level').geocode.nunique().to_dict())
    print('[2022] Territoires incomplets par niveau :',
          result.loc[result.data_status.eq('OBSERVE_INCOMPLET')]
          .groupby('admin_level').geocode.nunique().to_dict())
    return result


def merge_existing_2023_2025(existing, zip_2022, final):
    if not existing.is_file():
        raise FileNotFoundError(f'Extraction nationale 2023-2025 introuvable : {existing}')
    old = pd.read_csv(existing,sep=';',dtype={'geocode':str})
    missing = set(COLUMNS) - set(old.columns)
    if missing:
        raise ValueError(f'Colonnes manquantes 2023-2025 : {missing}')
    old = old[old.year.isin([2023,2024,2025])].copy()
    if set(old.year.unique()) != {2023,2024,2025}:
        raise ValueError('Le fichier existant ne contient pas les années 2023, 2024 et 2025')
    y2022 = import_2022(zip_2022)
    result = pd.concat([y2022,old[COLUMNS]], ignore_index=True)
    keys=['geocode','admin_level','year','age_group','sex']
    if result.duplicated(keys).any():
        raise ValueError('Doublons de géographie/année/âge/sexe avant export')
    final.parent.mkdir(parents=True,exist_ok=True)
    result.to_csv(final,sep=';',index=False,encoding='utf-8-sig',float_format='%.5f')
    print(f'[OK] {len(result):,} lignes dans {final}')
    print(result.groupby(['year','admin_level']).geocode.nunique().to_string())
    print('[NOTE] 2022 issu du tableau ACT1, géographie à harmoniser avec 2023.')
    print('[NOTE] 2024-2025 restent des PROXYS observés en 2023.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--integrer-2022", action="store_true", help="Ajouter ACT1 2022 au CSV existant, sans relancer MELODI")
    mode.add_argument("--all", action="store_true", help="Toutes les communes métropolitaines")
    mode.add_argument("--departments", nargs="+", help="Départements à traiter, ex. 01 26")
    mode.add_argument("--geocodes", nargs="+", help="Test de communes, ex. 01001")
    parser.add_argument("--levels", nargs="+", choices=["COM", "DEP", "REG"], default=["COM", "DEP", "REG"])
    parser.add_argument("--years", nargs="+", type=int, choices=[2023, 2024, 2025], default=[2023, 2024, 2025])
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--zip-2022", type=Path, default=DEFAULT_ZIP_2022)
    parser.add_argument("--final-output", type=Path, default=FINAL_OUTPUT)
    args = parser.parse_args()

    if args.integrer_2022:
        merge_existing_2023_2025(args.output,args.zip_2022,args.final_output)
        return

    observed = build_observed(args)
    output = []
    for year in sorted(set(args.years)):
        frame = observed.copy()
        frame["year"] = year
        if year > 2023:
            frame["data_status"] = "PROXY_2023_NON_OBSERVE"
        output.append(frame)
    final = pd.concat(output, ignore_index=True)[COLUMNS]
    final = final.sort_values(["year", "admin_level", "geocode", "age_group", "sex"])
    # Excel affiche plus proprement les effectifs arrondis, sans modifier les sources.
    final["workforce_residence"] = final["workforce_residence"].round(5)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    final.to_csv(args.output, index=False, sep=";", encoding="utf-8-sig")
    print(f"\n[OK] {len(final):,} lignes enregistrées dans : {args.output}")
    print("\nRépartition des territoires par niveau et année :")
    print(final.groupby(["year", "admin_level"]).geocode.nunique().to_string())
    print("[NOTE] COM, DEP, REG sont trois vues distinctes : ne jamais les additionner.")
    print("[NOTE] 2024 et 2025 sont des PROXYS 2023, non des observations.")
    print("[NOTE] Vérifier la concordance géographique 2026 avec les autres sources CalcCAFÉ.")


if __name__ == "__main__":
    main()
