"""CalcCAFE — livraison analytique 2022–2025.

Crée un dossier de livraison contenant trois tables de faits SÉPARÉES :
  1. Population résidente par territoire, année, groupe d'âge, sexe (script 35)
  2. Scolarisation au LIEU D'ÉTUDES (script 32b, données provisoires)
  3. Nuitées au niveau territoire-année (script 54 ; marchandes et non marchandes séparées)
Et une table des territoires/années permettant leur rapprochement, sans dupliquer
les totaux de tourisme sur chaque classe d'âge/sexe.

Ne complète aucune valeur manquante par zéro et ne fabrique pas d'observations.

Utilisation :
 python src/population/37_livraison_finale_cafe.py
 python src/population/37_livraison_finale_cafe.py --require-education --require-tourism
 python src/population/37_livraison_finale_cafe.py --population data/final/population/CAFE_POPULATION_2022_2025.csv
"""
from __future__ import annotations

import argparse
import csv
import shutil
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_POP = ROOT / "data/final/population/CAFE_POPULATION_2022_2025.csv"
DEFAULT_EDU = ROOT / "data/processed/population/students_etablissements_COM_2022_2025.csv"
DEFAULT_TOURISM = ROOT / "data/final/tourisme"
DEFAULT_OUT = ROOT / "data/final/CAFE_LIVRAISON_2022_2025"
YEARS = {2022, 2023, 2024, 2025}
POP_KEY = ["geocode", "admin_level", "year", "age_group", "sex"]
GEO_KEY = ["geocode", "admin_level", "year"]
LEVELS = {"COM", "DEP", "REG"}
TOURISM_KINDS = ("MARCHAND", "NON_MARCHAND")


def read_csv(path: Path) -> pd.DataFrame:
    if not path.is_file():
        raise FileNotFoundError(f"Source absente : {path}")
    return pd.read_csv(path, sep=";", encoding="utf-8-sig", dtype="string", low_memory=False)


def save_csv(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, sep=";", encoding="utf-8-sig", index=False)


def canonical_codes(df: pd.DataFrame, origin: str, *, level: str | None = None) -> pd.DataFrame:
    df = df.copy()
    if level is not None:
        df["admin_level"] = level
    for col in GEO_KEY:
        if col not in df:
            raise ValueError(f"{origin}: colonne obligatoire absente : {col}")
    df["admin_level"] = df["admin_level"].str.strip().str.upper()
    if (~df["admin_level"].isin(LEVELS)).any():
        raise ValueError(f"{origin}: admin_level hors COM/DEP/REG")
    df["geocode"] = df["geocode"].str.strip().str.upper()
    # Préserver 2A/2B et les zéros significatifs. Départements et régions restent à 2 caractères.
    numeric = df["geocode"].str.fullmatch(r"\d+", na=False)
    widths = df["admin_level"].map({"COM": 5, "DEP": 2, "REG": 2}).astype(int)
    df.loc[numeric, "geocode"] = [str(x).zfill(int(width)) for x, width in zip(
        df.loc[numeric, "geocode"], widths[numeric]
    )]
    df["year"] = pd.to_numeric(df["year"], errors="coerce").astype("Int64")
    if df[GEO_KEY].isna().any().any() or (~df["year"].isin(YEARS)).any():
        raise ValueError(f"{origin}: année/code/niveau manquant ou hors 2022–2025")
    return df


def copy_population(path: Path, dest: Path, *, chunk_size: int = 200_000) -> tuple[pd.DataFrame, list[dict]]:
    """Copie le fichier source et contrôle les clés par morceaux, sans charger 1,67 M lignes en RAM."""
    if not path.is_file():
        raise FileNotFoundError(f"Lancer d'abord le script 35 : {path}")
    unique = set()
    chunks = []
    qa = []
    count = 0
    for chunk in pd.read_csv(path, sep=";", encoding="utf-8-sig", dtype="string", chunksize=chunk_size):
        missing = set(POP_KEY + ["residents", "workforce", "students", "retirees"]) - set(chunk.columns)
        if missing:
            raise ValueError(f"Population : colonnes absentes : {sorted(missing)}")
        chunk = canonical_codes(chunk, str(path))
        chunk["sex"] = chunk["sex"].str.strip().str.upper()
        chunk["age_group"] = chunk["age_group"].str.strip()
        if chunk[POP_KEY].isna().any().any():
            raise ValueError("Population : clés incomplètes")
        index = pd.MultiIndex.from_frame(chunk[POP_KEY])
        if index.has_duplicates:
            raise ValueError("Population : doublons dans un bloc")
        overlap = set(index).intersection(unique)
        if overlap:
            raise ValueError(f"Population : doublons entre blocs, exemple {next(iter(overlap))}")
        unique.update(index)
        count += len(chunk)
        chunks.append(chunk[GEO_KEY].drop_duplicates())
        for (year, level), group in chunk.groupby(["year", "admin_level"], dropna=False):
            entry = {"dataset": "population", "year": int(year), "admin_level": level,
                     "rows": len(group), "value_missing": "", "warning": ""}
            entry["value_missing"] = "|".join(f"{v}:{int(group[v].isna().sum())}" for v in
                                           ("residents", "workforce", "students", "retirees"))
            qa.append(entry)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, dest)
    territory = pd.concat(chunks, ignore_index=True).drop_duplicates(GEO_KEY)
    if territory.duplicated(GEO_KEY).any():
        raise ValueError("Population : doublons dans inventaire territorial")
    print(f"[OK] Population : {count:,} lignes copiées / {len(territory):,} territoire-années")
    return territory, qa


def create_education(path: Path, dest: Path, territory: pd.DataFrame) -> tuple[pd.DataFrame, list[dict]]:
    """Les élèves au lieu d'études restent sur une table DISTINCTE de students résidents."""
    if not path.exists():
        print(f"[ABSENT] Établissements : {path}")
        return pd.DataFrame(), []
    df = read_csv(path)
    cols = ["geocode", "year", "education_level", "sex", "source_system", "source_dataset",
            "source_year", "population_basis", "data_status", "students"]
    missing = set(cols) - set(df.columns)
    if missing:
        raise ValueError(f"Établissements : colonnes manquantes : {sorted(missing)}")
    df = canonical_codes(df, str(path), level="COM")
    df["sex"] = df["sex"].str.strip().str.upper().replace({"MALE":"M", "FEMALE":"F"})
    if (~df["population_basis"].eq("LIEU_ETUDES")).any():
        raise ValueError("Établissements : population_basis doit être LIEU_ETUDES")
    dims = ["geocode", "year", "education_level", "sex", "source_system", "source_dataset",
            "source_year", "population_basis", "data_status"]
    # Geo reference status peut distinguer des estimations : conserver pour traçabilité.
    if "geo_reference_status" in df:
        dims.append("geo_reference_status")
    if df.duplicated(dims).any():
        raise ValueError("Établissements : doublons de dimensions, vérifier l'agrégation du script 32b")
    counts = pd.to_numeric(df["students"], errors="coerce")
    if counts.lt(0).any():
        raise ValueError("Établissements : effectifs négatifs")
    df["students"] = counts.astype("Float64")
    df["data_status"] = df["data_status"].fillna("NON_DOCUMENTE")
    df["delivery_status"] = "PROVISOIRE_UAI_ET_AGREGEABILITE_A_VALIDER"
    save_csv(df, dest)
    coverage = territory.loc[territory.admin_level.eq("COM"), GEO_KEY].merge(
        df[GEO_KEY].drop_duplicates().assign(education_data_present=True),
        on=GEO_KEY, how="left", validate="one_to_one"
    )
    summary = [{"dataset":"etablissements_lieu_etudes", "year": int(year), "admin_level":"COM",
                "rows": len(g), "value_missing": str(int(g.students.isna().sum())),
                "warning":"UAI chevauchants exclus; géolocalisation et ESR à contrôler"}
               for year,g in df.groupby("year")]
    print(f"[OK] Établissements : {len(df):,} lignes, {coverage.education_data_present.eq(True).sum():,} correspondances territoire-années")
    return df, summary


def create_tourism(folder: Path, outdir: Path) -> tuple[pd.DataFrame, list[dict]]:
    """Ne jamais fusionner les nuits avec les lignes âge/sexe de la population."""
    records = []
    qa = []
    for year in sorted(YEARS):
        for kind in TOURISM_KINDS:
            source = folder / str(year) / f"CAFE_TOURISME_{year}_{kind}_V2.csv"
            if not source.exists():
                print(f"[ABSENT] Tourisme {kind} {year} : {source}")
                continue
            df = read_csv(source)
            if not {"geocode", "admin_level"}.issubset(df.columns):
                raise ValueError(f"Tourisme {kind} {year}: geocode/admin_level absents")
            df["year"] = str(year)
            df = canonical_codes(df, str(source))
            if df.duplicated(GEO_KEY).any():
                raise ValueError(f"Tourisme {kind} {year}: doublon territoire/année")
            df["tourism_source_category"] = kind
            for col in df:
                if col.endswith("_year") or col.endswith(tuple("_"+m for m in (
                    "january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"))):
                    if col in {"source_year"}: continue
                    number = pd.to_numeric(df[col], errors="coerce")
                    if number.lt(0).any():
                        raise ValueError(f"Tourisme {kind} {year}: {col} négatif")
            save_csv(df, outdir / f"CAFE_TOURISME_{year}_{kind}.csv")
            records.append(df[GEO_KEY + ["tourism_source_category"]])
            qa.append({"dataset":f"tourisme_{kind.lower()}","year":year,
                       "admin_level":"MULTI", "rows": len(df), "value_missing":"",
                       "warning":"Vérifier contrôles COM/DEP/REG et saison camping du script 54"})
            print(f"[OK] Tourisme {kind} {year} : {len(df):,} lignes")
    if not records:
        return pd.DataFrame(), qa
    return pd.concat(records, ignore_index=True), qa


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--population", type=Path, default=DEFAULT_POP)
    ap.add_argument("--education", type=Path, default=DEFAULT_EDU)
    ap.add_argument("--tourism-dir", type=Path, default=DEFAULT_TOURISM)
    ap.add_argument("--output-dir", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--require-education", action="store_true")
    ap.add_argument("--require-tourism", action="store_true")
    args = ap.parse_args()
    out = args.output_dir
    out.mkdir(parents=True, exist_ok=True)
    territory, qa = copy_population(args.population, out / "CAFE_POPULATION_AGE_SEXE_2022_2025.csv")
    edu, eduqa = create_education(args.education, out / "CAFE_ETABLISSEMENTS_LIEU_ETUDES_2022_2025.csv", territory)
    qa.extend(eduqa)
    if args.require_education and edu.empty:
        raise ValueError("La source Éducation obligatoire est absente")
    tour, tq = create_tourism(args.tourism_dir, out)
    qa.extend(tq)
    if args.require_tourism and tour.empty:
        raise ValueError("Les sources Tourisme obligatoires sont absentes")
    territory["population_data_present"] = True
    if not edu.empty:
        e = edu[GEO_KEY].drop_duplicates().assign(education_place_study_present=True)
        territory = territory.merge(e, on=GEO_KEY, how="left", validate="one_to_one")
    else:
        territory["education_place_study_present"] = pd.NA
    if not tour.empty:
        for kind in TOURISM_KINDS:
            t = tour.loc[tour.tourism_source_category.eq(kind), GEO_KEY].drop_duplicates().assign(**{f"tourism_{kind.lower()}_present":True})
            territory = territory.merge(t, on=GEO_KEY, how="left", validate="one_to_one")
    for name in ("education_place_study_present", "tourism_marchand_present", "tourism_non_marchand_present"):
        if name not in territory:
            territory[name] = pd.NA
    territory = territory.sort_values(["year", "admin_level", "geocode"], kind="stable")
    save_csv(territory, out / "CAFE_INDEX_TERRITOIRES_ANNEES.csv")
    save_csv(pd.DataFrame(qa), out / "CAFE_CONTROLES_LIVRAISON.csv")
    manifest = pd.DataFrame([
        {"table":"CAFE_POPULATION_AGE_SEXE_2022_2025.csv", "grain":"geocode+admin_level+year+age_group+sex",
         "usage":"Résidents/actifs/étudiants au domicile, retraités estimés", "limitation":"Étudiants et retraités non validés selon statuts"},
        {"table":"CAFE_ETABLISSEMENTS_LIEU_ETUDES_2022_2025.csv", "grain":"geocode+year+education_level+sex+source_dataset+provenance",
         "usage":"Effectifs au lieu d'études", "limitation":"Ne pas sommer ALL avec F/M; UAI et ESR non validés"},
        {"table":"CAFE_TOURISME_{year}_{kind}.csv", "grain":"geocode+admin_level+year+catégorie",
         "usage":"Nuitées, saison et autres estimations du script 54", "limitation":"Ne pas additionner COM/DEP/REG ni saison et annuel"},
        {"table":"CAFE_INDEX_TERRITOIRES_ANNEES.csv", "grain":"geocode+admin_level+year",
         "usage":"Clés de liaison et présence de sources", "limitation":"Les colonnes present ne sont pas des effectifs"},
    ])
    save_csv(manifest, out / "LIRE_AVANT_DICTIONNAIRE_TABLES.csv")
    print(f"[OK] Livraison produite : {out}")
    print("[NOTE] Trois faits séparés : population / établissements / tourisme. Pas de jointure âge/sexe avec les nuitées.")
    print("[NOTE] Les chevauchements UAI 2022 et autres anomalies doivent être résolus avant une validation statistique.")


if __name__ == "__main__":
    main()
