"""CalcCAFE — Retraités ou préretraités INSEE POP5, 2022–2025.

Sources :
  data/processed/population/{year}/residents_{year}.csv (seniors)
  data/raw/population/TD_POP5_2022_csv.zip (POP5 RP2022 réel)
  data/raw/population/pop5_retirees_2023.csv / .zip (si véritable POP5 disponible)

Sorties :
  data/processed/population/retirees_2022_2025.csv
  data/processed/population/retirees_totaux_15plus_2022_2025.csv
  data/processed/population/controle_retirees_2022_2025.csv
  data/processed/population/controle_retirees_2022_2025.txt

Principes :
  - TACTR=21 = retraités/préretraités (pas tous les seniors).
  - AGEQ65=065 = 65 ans ou plus. Les autres âges sont conservés sans
    fabriquer artificiellement les groupes d'âge CalcCAFE.
  - 2024–2025 = proxy 2023 seulement si une source POP5 2023 existe.
  - Pas de double compte entre COM / DEP / REG, ni âges détaillés / total.
  - Les valeurs manquantes restent manquantes.

Usage : python src/population/33_retirees.py --raw-dir data/raw/population
"""
from __future__ import annotations

import argparse
import io
import re
import zipfile
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
INPUT = ROOT / "data" / "processed" / "population"
RAW = ROOT / "data" / "raw" / "population"
OUT = INPUT / "retirees_2022_2025.csv"
YEARS = (2022, 2023, 2024, 2025)
KEY = ["geocode", "admin_level", "year", "age_group", "sex"]
ORDER = KEY + [
    "residents_seniors", "retirees", "source_year", "data_status",
    "retirees_source_year", "retirees_status", "method",
]
AGE_CODES = [f"{age:03d}" for age in range(15, 70, 5)]  # 015,...,065
SEX_MAP = {"1": "M", "2": "F", "M": "M", "F": "F", "H": "M",
           "MALE": "M", "FEMALE": "F", "HOMME": "M", "FEMME": "F"}
LEVEL_MAP = {"COM": "COM", "COMMUNE": "COM", "DEP": "DEP", "DEPARTEMENT": "DEP",
             "DÉPARTEMENT": "DEP", "REG": "REG", "REGION": "REG", "RÉGION": "REG"}


def normalise_geo(value, level):
    if pd.isna(value):
        return None
    code = str(value).strip().upper()
    if "-" in code:
        code = code.rsplit("-", 1)[-1]
    if level == "COM":
        if re.fullmatch(r"\d{1,5}", code):
            code = code.zfill(5)
        return code if re.fullmatch(r"(?:\d{5}|2[AB]\d{3})", code) else None
    if level in ("DEP", "REG"):
        if code.isdigit():
            code = code.zfill(2)
        return code if re.fullmatch(r"(?:\d{2}|2[AB])", code) else None
    return None


def normalise_level(value):
    if pd.isna(value):
        return None
    return LEVEL_MAP.get(str(value).strip().upper())


def normalise_sex(value):
    if pd.isna(value):
        return None
    return SEX_MAP.get(str(value).strip().upper())


def nombres(series):
    return pd.to_numeric(series.astype("string").str.strip().str.replace(",", ".", regex=False),
                         errors="coerce")


def load_seniors(year: int, folder: Path) -> pd.DataFrame:
    path = folder / str(year) / f"residents_{year}.csv"
    if not path.is_file():
        raise FileNotFoundError(f"Résidents absents : {path}")
    df = pd.read_csv(path, sep=";", encoding="utf-8-sig", dtype=str, low_memory=False)
    required = set(KEY + ["residents", "source_year", "data_status"])
    if missing := required - set(df.columns):
        raise ValueError(f"{path.name} : colonnes absentes : {sorted(missing)}")
    # Normaliser avant de filtrer et rechercher les doublons.
    df["age_group"] = df["age_group"].astype("string").str.strip().str.lower()
    df["admin_level"] = df["admin_level"].map(normalise_level)
    df["sex"] = df["sex"].map(normalise_sex)
    df["geocode"] = [normalise_geo(c, n) for c, n in zip(df["geocode"], df["admin_level"])]
    df["year"] = pd.to_numeric(df["year"], errors="raise").astype(int)
    if not df["year"].eq(year).all():
        raise ValueError(f"{path.name} : année incohérente")
    if df[["geocode", "admin_level", "sex"]].isna().any().any():
        raise ValueError(f"{path.name} : géographie ou sexe invalide")
    if df.duplicated(KEY).any():
        raise ValueError(f"{path.name} : clé dupliquée avant filtrage")
    df = df.loc[df["age_group"].eq("seniors")].copy()
    if df.empty:
        raise ValueError(f"{path.name} : aucune classe seniors")
    df["residents_seniors"] = nombres(df["residents"])
    if df["residents_seniors"].lt(0).any():
        raise ValueError(f"{path.name} : seniors négatifs")
    if df[["source_year", "data_status"]].isna().any().any():
        raise ValueError(f"{path.name} : provenance résidents absente")
    return df[KEY + ["residents_seniors", "source_year", "data_status"]].copy()


def read_csv_source(path: Path) -> pd.DataFrame:
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as archive:
            entries = [p for p in archive.namelist() if p.lower().endswith(".csv")
                       and not p.startswith("__MACOSX/")]
            if not entries:
                raise ValueError(f"{path.name} : ZIP sans CSV")
            preferred = [p for p in entries if "pop5" in p.lower()]
            if len(preferred) == 1:
                member = preferred[0]
            elif len(entries) == 1:
                member = entries[0]
            else:
                raise ValueError(f"{path.name} : plusieurs CSV ambigus : {entries}; "
                                 "extraire explicitement les données POP5 pertinentes")
            data = archive.read(member)
        print(f"[LECTURE] {path.name} → {member}")
        return pd.read_csv(io.BytesIO(data), sep=None, engine="python",
                           dtype=str, encoding="utf-8-sig")
    return pd.read_csv(path, sep=None, engine="python",
                       dtype=str, encoding="utf-8-sig")


def parse_pop5(path: Path, year: int) -> pd.DataFrame:
    """Renvoie les retraités par territoire, sexe et classe d'âge POP5, sans totaux superposés."""
    df = read_csv_source(path)
    df.columns = [str(x).strip().upper() for x in df.columns]
    rename = {"NIVGEO": "ADMIN_LEVEL", "GEO_OBJECT": "ADMIN_LEVEL",
              "CODGEO": "GEOCODE", "GEO": "GEOCODE", "NB": "VALUE",
              "OBS_VALUE": "VALUE", "OBS_VALUE_NIVEAU": "VALUE",
              "RETIREES": "VALUE", "VALEUR": "VALUE", "SEX": "SEXE", "AGE_GROUP": "AGEQ65"}
    for before, after in rename.items():
        if before in df.columns and after not in df.columns:
            df = df.rename(columns={before: after})
    required = {"GEOCODE", "SEXE", "AGEQ65", "VALUE"}
    if missing := required - set(df.columns):
        raise ValueError(f"{path.name} : schéma non reconnu, absentes : {sorted(missing)}; "
                         f"colonnes : {list(df.columns[:20])}")
    # Ne pas accepter implicitement un fichier POP5 d'une autre thématique.
    if "TACTR" in df.columns:
        df["TACTR"] = df["TACTR"].astype("string").str.strip().str.upper()
        allowed = {"21", "RETRAITES", "RETRAITÉS", "RETRAITES OU PRERETRAITES",
                   "RETRAITÉS OU PRÉRETRAITÉS"}
        if not df["TACTR"].isin(allowed).any():
            raise ValueError(f"{path.name} : aucune ligne TACTR=21")
        df = df.loc[df["TACTR"].isin(allowed)].copy()
    elif "RETIREES" not in [str(x).strip().upper() for x in read_column_names(path)]:
        raise ValueError(f"{path.name} : ni TACTR, ni colonne RETIREES explicitement dédiée")

    if "ADMIN_LEVEL" in df.columns:
        df["admin_level"] = df["ADMIN_LEVEL"].map(normalise_level)
    else:
        # Sans niveau, seul le format communal à 5 caractères est non ambigu.
        values = df["GEOCODE"].astype("string").str.strip().str.upper()
        if not values.str.fullmatch(r"(?:\d{5}|2[AB]\d{3})", na=False).all():
            raise ValueError(f"{path.name} : ADMIN_LEVEL/NIVGEO requis pour DEP/REG")
        df["admin_level"] = "COM"
    # POP5 peut aussi contenir EPCI, arrondissements, France, etc. :
    # on ne garde que les trois niveaux utilisés par CalcCAFE.
    excluded = int(df["admin_level"].isna().sum())
    if excluded:
        print(f"[POP5 {year}] {excluded:,} lignes hors COM/DEP/REG ignorées")
    df = df.loc[df["admin_level"].notna()].copy()
    if df.empty:
        raise ValueError(f"{path.name} : aucune ligne COM/DEP/REG")
    df["geocode"] = [normalise_geo(c, level) for c, level in zip(df["GEOCODE"], df["admin_level"])]
    df["sex"] = df["SEXE"].map(normalise_sex)
    if df[["admin_level", "geocode", "sex"]].isna().any().any():
        invalid = df[df[["admin_level", "geocode", "sex"]].isna().any(axis=1)]
        raise ValueError(f"{path.name} : géographie / sexe invalides, exemples : "
                         f"{invalid[['GEOCODE', 'SEXE']].head(5).to_dict('records')}")
    raw_age = df["AGEQ65"].astype("string").str.strip().str.lower()
    # L'INSEE utilise 015..065, le dernier code signifie 65 ans ou plus.
    synonyms = {"65+": "065", "65 ans ou plus": "065", "65 et plus": "065", "seniors": "065"}
    raw_age = raw_age.replace(synonyms)
    if not raw_age.isin(AGE_CODES).all():
        unknown = sorted(raw_age.loc[~raw_age.isin(AGE_CODES)].dropna().unique().tolist())
        raise ValueError(f"{path.name} : classes d'âge inconnues : {unknown[:20]}. "
                         "Ne pas mélanger ensembles et tranches détaillées.")
    df["age_group"] = raw_age.map(lambda x: "seniors" if x == "065" else f"pop5_{x}")
    df["retirees"] = nombres(df["VALUE"])
    if df["retirees"].lt(0).any():
        raise ValueError(f"{path.name} : retraités négatifs")
    if df.duplicated(["admin_level", "geocode", "sex", "age_group"]).any():
        raise ValueError(f"{path.name} : doublons niveau / géographie / sexe / âge")
    df["year"] = year
    return df[["geocode", "admin_level", "year", "sex", "age_group", "retirees"]].copy()


def read_column_names(path: Path) -> list[str]:
    # Pour les fichiers normalisés, vérifier la présence réelle de RETIREES.
    if path.suffix.lower() != '.zip':
        return list(pd.read_csv(path, sep=None, engine='python', nrows=0,
                                encoding='utf-8-sig').columns)
    with zipfile.ZipFile(path) as z:
        entries = [p for p in z.namelist() if p.lower().endswith('.csv')]
        preferred = [p for p in entries if 'pop5' in p.lower()]
        member = preferred[0] if len(preferred) == 1 else entries[0]
        with z.open(member) as f:
            return list(pd.read_csv(f, sep=None, engine='python', nrows=0,
                                    encoding='utf-8-sig').columns)


def total_report(df, target, year):
    """Résumés 15+ par sexe et niveau. Les niveaux ne sont jamais additionnés entre eux."""
    counts = df.groupby(["year", "admin_level", "geocode", "sex"], dropna=False).agg(
        retiree_total=("retirees", lambda s: s.sum(min_count=len(s))),
        classes_disponibles=("retirees", lambda s: int(s.notna().sum())),
        classes_attendues=("retirees", "size"),
    ).reset_index()
    counts["retirees_status"] = ("OBSERVE_INSEE_POP5" if target == year
                                  else "PROXY_2023_NON_OBSERVE")
    counts["retirees_source_year"] = year
    return counts


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input-dir", type=Path, default=INPUT)
    ap.add_argument("--raw-dir", type=Path, default=RAW)
    ap.add_argument("--output", type=Path, default=OUT)
    args = ap.parse_args()

    seniors = {year: load_seniors(year, args.input_dir) for year in YEARS}
    observed = {}
    for year, filenames in {
        2022: ["TD_POP5_2022_csv.zip", "pop5_retirees_2022.csv"],
        2023: ["pop5_retirees_2023.csv", "pop5_retirees_2023.zip"],
    }.items():
        path = next((args.raw_dir / name for name in filenames if (args.raw_dir / name).is_file()), None)
        if path:
            observed[year] = parse_pop5(path, year)
            print(f"[POP5 {year}] {len(observed[year]):,} lignes : {path.name}")
        else:
            print(f"[POP5 {year}] source absente, pas d'invention de retraités")

    all_years = []
    totals_all = []
    controls = []
    for year in YEARS:
        seniors_year = seniors[year].copy()
        year_src = year if year in observed else (2023 if year >= 2024 and 2023 in observed else None)
        seniors_year["retirees"] = float("nan")
        seniors_year["retirees_source_year"] = pd.NA
        seniors_year["retirees_status"] = "NON_DISPONIBLE_POP5"
        seniors_year["method"] = "SENIORS_NON_EQUIVALENTS_RETRAITES"
        parts = [seniors_year[ORDER]]
        if year_src is not None:
            pop = observed[year_src].copy()
            pop["year"] = year
            inventory = seniors_year[["geocode", "admin_level"]].drop_duplicates()
            # Jointure à deux clés : les régions/départements peuvent partager un code.
            pop = pop.merge(inventory, on=["geocode", "admin_level"], how="inner",
                            validate="many_to_one")
            pop["retirees_source_year"] = year_src
            pop["retirees_status"] = ("OBSERVE_INSEE_POP5" if year_src == year
                                      else "PROXY_2023_NON_OBSERVE")
            pop["method"] = ("POP5_TACTR_21" if year_src == year
                             else "REPORT_POP5_2023_SANS_PROJECTION")
            # On ne remplace jamais la provenance des résidents par celle de POP5.
            pop["residents_seniors"] = float("nan")
            pop["source_year"] = pd.NA
            pop["data_status"] = pd.NA
            age65 = pop.loc[pop["age_group"].eq("seniors"),
                            ["geocode", "admin_level", "sex", "retirees", "retirees_source_year",
                             "retirees_status", "method"]]
            # Fusion du retraité 65+ avec la ligne seniors existante.
            left = seniors_year.drop(columns=["retirees", "retirees_source_year", "retirees_status", "method"])
            left = left.merge(age65, on=["geocode", "admin_level", "sex"], how="left",
                              validate="one_to_one")
            left["retirees_status"] = left["retirees_status"].fillna("NON_DISPONIBLE_POP5")
            left["method"] = left["method"].fillna("SENIORS_NON_EQUIVALENTS_RETRAITES")
            parts = [left[ORDER], pop.loc[~pop["age_group"].eq("seniors"), ORDER]]
            totals = pop.groupby(["geocode", "admin_level", "year", "sex"], dropna=False)["retirees"].agg(
                lambda s: s.sum(min_count=len(s))).reset_index(name="retirees_total_15plus")
            totals["retirees_source_year"] = year_src
            totals["retirees_status"] = ("OBSERVE_INSEE_POP5" if year_src == year
                                          else "PROXY_2023_NON_OBSERVE")
            totals["classes_attendues"] = len(AGE_CODES)
            count_classes = pop.groupby(["geocode", "admin_level", "year", "sex"])["age_group"].nunique().reset_index(name="classes_disponibles")
            totals = totals.merge(count_classes, on=["geocode", "admin_level", "year", "sex"], validate="one_to_one")
            # Le total 15+ n'est complet que si les 11 classes sont présentes et renseignées.
            totals.loc[totals["classes_disponibles"].ne(len(AGE_CODES)), "retirees_total_15plus"] = float("nan")
            totals_all.append(totals)
        all_years.append(pd.concat(parts, ignore_index=True))

    result = pd.concat(all_years, ignore_index=True)
    if result.duplicated(KEY).any():
        raise ValueError("Clés doublonnées : géographie / année / âge / sexe")
    result.sort_values(["year", "admin_level", "geocode", "age_group", "sex"],
                       inplace=True, kind="stable")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(args.output, sep=";", index=False, encoding="utf-8-sig", float_format="%.5f")

    total_path = args.output.parent / "retirees_totaux_15plus_2022_2025.csv"
    if totals_all:
        pd.concat(totals_all, ignore_index=True).to_csv(
            total_path, sep=";", index=False, encoding="utf-8-sig", float_format="%.5f")
    else:
        pd.DataFrame(columns=["geocode", "admin_level", "year", "sex",
                              "retirees_total_15plus", "retirees_source_year", "retirees_status",
                              "classes_attendues", "classes_disponibles"]).to_csv(
            total_path, sep=";", index=False, encoding="utf-8-sig")

    lines = ["CalcCAFE — Audit retraités POP5 2022–2025",
             "Retraités = activité TACTR 21, seniors = âge 65+.",
             "Ne jamais additionner COM, DEP, REG entre eux.",
             "Les données de retraités 2024/2025 sont un proxy 2023 si disponible."]
    for (year, level), group in result.groupby(["year", "admin_level"]):
        senior_rows = group.loc[group["age_group"].eq("seniors")]
        good = int(senior_rows["retirees"].notna().sum())
        total = len(senior_rows)
        bad = int((senior_rows["retirees"].notna()
                   & senior_rows["residents_seniors"].notna()
                   & (senior_rows["retirees"] > senior_rows["residents_seniors"] + 0.01)).sum())
        controls.append({"year": year, "admin_level": level,
                         "territoires": group["geocode"].nunique(),
                         "lignes_seniors": total, "seniors_pop5_disponibles": good,
                         "retraites65_superieurs_seniors": bad})
        lines.append(f"{year} {level}: {group['geocode'].nunique()} territoires; "
                     f"{good}/{total} lignes retraités 65+; "
                     f"{bad} dépassements des seniors")
    pd.DataFrame(controls).to_csv(args.output.parent / "controle_retirees_2022_2025.csv",
                                  sep=";", index=False, encoding="utf-8-sig")
    report = args.output.parent / "controle_retirees_2022_2025.txt"
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n[OK] Détail : {args.output}")
    print(f"[OK] Totaux 15+ : {total_path}")
    print(f"[OK] Contrôles : {report}")


if __name__ == "__main__":
    main()
