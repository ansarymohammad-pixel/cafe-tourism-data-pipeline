# -*- coding: utf-8 -*-
"""CalcCAFÉ — flux INSEE domicile-travail et domicile-études, 2022–2025.

Adaptation autonome de la logique de get_mobility_data() de gistools (T. Fardet).
- 2022/2023 : données observées disponibles sur insee.fr (bases CSV complètes).
- 2024/2025 : non publiées au 30/11/2026 ; aucun résultat par défaut.
  L'option explicite --proxy-2023 permet une COPIE 2023 balisée comme proxy.
- Association département/région sans gistools par défaut ; --use-gistools
  permet d'essayer les limites administratives fournies par gistools.

Exemples :
  python src/population/03_mobilites_INSEE_2022_2025.py --years 2022 2023
  python src/population/03_mobilites_INSEE_2022_2025.py --years 2022 2023 2024 2025 --proxy-2023
  python src/population/03_mobilites_INSEE_2022_2025.py --years 2023 --dest travail
  python src/population/03_mobilites_INSEE_2022_2025.py --years 2023 --dest etude --no-download

Dépendance : pandas. N'utiliser que des CSV/ZIP complets, pas les fichiers
Excel INSEE filtrés aux seuls flux > 100. Le CSV source est conservé.
"""
from __future__ import annotations

import argparse
import io
import re
import sys
import urllib.request
from pathlib import Path
from zipfile import ZipFile

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = ROOT / "data" / "raw" / "mobilite"
OUT_DIR = ROOT / "data" / "processed" / "mobilite"
YEARS = (2022, 2023, 2024, 2025)
DESTS = ("travail", "etude")

# Identifiants des pages INSEE, vérifiés pour 2022 et 2023.
INSEE_IDS = {
    2022: {"travail": "8582949", "etude": "8582969"},
    2023: {"travail": "8998300", "etude": "8998322"},
}

# Régions de métropole et départements d'outre-mer.
REGIONS = {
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
    "01": "971",  # Guadeloupe
    "02": "972",  # Martinique
    "03": "973",  # Guyane
    "04": "974",  # La Réunion
    "06": "976",  # Mayotte, si référencée
}
DEP_TO_REGION = {dep: region for region, deps in REGIONS.items() for dep in deps.split()}


def insee_url(year: int, dest: str) -> str:
    if year not in INSEE_IDS:
        raise ValueError(f"Aucune archive officielle enregistrée pour {year}. Pas de téléchargement inventé.")
    # Même schéma de nommage que le code original pour les années >= 2022.
    base = f"base-flux-mobilite-domicile-lieu-{dest}-{year}_csv.zip"
    return f"https://www.insee.fr/fr/statistiques/fichier/{INSEE_IDS[year][dest]}/{base}"


def download_zip(year: int, dest: str, folder: Path, *, allow_download: bool) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"base-flux-mobilite-domicile-lieu-{dest}-{year}_csv.zip"
    if target.is_file() and target.stat().st_size:
        return target
    if not allow_download:
        raise FileNotFoundError(f"Archive manquante (mode --no-download) : {target}")
    url = insee_url(year, dest)
    print(f"  Téléchargement {year} {dest} : {url}", flush=True)
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 CalcCAFE/1.0"})
    tmp = target.with_suffix(".zip.part")
    try:
        with urllib.request.urlopen(request, timeout=90) as response, tmp.open("wb") as writer:
            while block := response.read(1024 * 1024):
                writer.write(block)
        if not ZipFile(tmp).testzip() is None:
            raise ValueError("Archive téléchargée corrompue")
        tmp.replace(target)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    return target


def read_zip_csv(path: Path, year: int, dest: str) -> pd.DataFrame:
    with ZipFile(path) as archive:
        names = [name for name in archive.namelist() if name.lower().endswith((".csv", ".txt"))]
        if not names:
            raise ValueError(f"Aucun CSV/TXT dans {path}")
        # Éviter les documents annexes : repérer le tableau de flux par ses colonnes.
        prefix = f"NBFLUX_C{str(year)[-2:]}_"
        dest_col = "DCLT" if dest == "travail" else "DCETU"
        candidates = []
        for name in names:
            with archive.open(name) as stream:
                sample = stream.readline().decode("utf-8-sig", errors="replace").strip().upper()
            if ("CODGEO" in sample or "COMMUNE" in sample) and dest_col in sample and prefix in sample:
                candidates.append(name)
        if len(candidates) != 1:
            raise ValueError(f"Impossible d'identifier le CSV flux {dest} {year} dans {path} : {names}")
        selected = candidates[0]
        with archive.open(selected) as stream:
            content = io.BytesIO(stream.read())
        try:
            df = pd.read_csv(content, sep=";", dtype=str, encoding="utf-8-sig", low_memory=False)
        except UnicodeDecodeError:
            content.seek(0)
            df = pd.read_csv(content, sep=";", dtype=str, encoding="iso-8859-15", low_memory=False)
    df.columns = df.columns.str.strip().str.replace("\ufeff", "", regex=False)
    return df


def departement(code: object) -> str | None:
    if pd.isna(code):
        return None
    value = str(code).strip().upper()
    if re.fullmatch(r"97[1-6]\d{2}", value):
        return value[:3]
    if re.fullmatch(r"2[AB]\d{3}", value):
        return value[:2]
    if re.fullmatch(r"\d{5}", value):
        # 20xxx est un code historique de Corse à vérifier dans le référentiel.
        return value[:2]
    return None  # pays étranger, valeur inconnue, code agrégé, etc.


def admin_mapping_with_gistools() -> dict[str, str]:
    try:
        import gistools as gt
    except ImportError as exc:
        raise RuntimeError("gistools n'est pas installé. Retirer --use-gistools ou installer la bibliothèque.") from exc
    boundaries = gt.admin.get_admin_boundaries("France", admin_level=2)
    if not {"admin2", "admin1"}.issubset(boundaries.columns):
        raise ValueError("Colonnes admin2/admin1 manquantes dans gistools")
    return dict(zip(boundaries["admin2"].astype(str), boundaries["admin1"].astype(str)))


def transform(df: pd.DataFrame, year: int, dest: str, *, geo_map: dict[str, str],
              data_year: int | None = None) -> pd.DataFrame:
    source_year = data_year or year
    dest_col = "DCLT" if dest == "travail" else "DCETU"
    flux_col = (f"NBFLUX_C{str(source_year)[-2:]}_ACTOCC15P" if dest == "travail"
                else f"NBFLUX_C{str(source_year)[-2:]}_SCOL02P")
    if "CODGEO" not in df and "COMMUNE" in df:
        df = df.rename(columns={"COMMUNE": "CODGEO"})
    required = {"CODGEO", dest_col, flux_col}
    if not required.issubset(df.columns):
        raise ValueError(f"Colonnes INSEE manquantes : {sorted(required - set(df.columns))}; présent : {list(df.columns)}")
    result = df[["CODGEO", dest_col, flux_col]].copy()
    result["CODGEO"] = result["CODGEO"].str.strip().str.upper()
    result[dest_col] = result[dest_col].str.strip().str.upper()
    # Certains flux INSEE n'ont pas de destination connue. On conserve ces
    # effectifs dans une catégorie explicite, sans les attribuer à une commune.
    for col, marker in (("CODGEO", "INCONNU_RES"), (dest_col, "INCONNU_DEST")):
        missing = result[col].isna() | result[col].eq('')
        if missing.any():
            print(f"  [ATTENTION] {int(missing.sum())} lignes {col} sans code -> {marker}")
            result.loc[missing, col] = marker
    values = pd.to_numeric(result[flux_col].str.replace(",", ".", regex=False), errors="coerce")
    if values.isna().any() or (values < 0).any():
        raise ValueError(f"Flux non numériques, manquants ou négatifs : {int(values.isna().sum())}")
    result["flux"] = values.astype(float)
    result["admin2_out"] = result["CODGEO"].map(departement)
    result["admin2_in"] = result[dest_col].map(departement)
    result["admin1_out"] = result["admin2_out"].map(geo_map)
    result["admin1_in"] = result["admin2_in"].map(geo_map)
    result["year"] = year
    result["source_year"] = source_year
    result["data_status"] = "OBSERVE" if year == source_year else "PROXY_2023_NON_OBSERVE"
    result["mobility_type"] = dest
    result["source_flux_column"] = flux_col
    # Un identifiant de commune non reconnu dans la zone de départ peut indiquer
    # un territoire hors champ ; ne pas assimiler aux communes métropolitaines.
    if result["admin2_out"].isna().any():
        print(f"  [INFO] {int(result['admin2_out'].isna().sum()):,} origines sans département standard")
    return result


def export(data: pd.DataFrame, year: int, dest: str, folder: Path) -> None:
    target = folder / str(year)
    target.mkdir(parents=True, exist_ok=True)
    main_file = target / f"flux_mobilite_{dest}_{year}.csv"
    data.to_csv(main_file, sep=";", index=False, encoding="utf-8-sig")
    # Ne pas confondre : somme par CODGEO = actifs occupés RÉSIDANT dans la
    # commune ; somme par destination = actifs TRAVAILLANT/ÉTUDIANT là-bas.
    dest_col = "DCLT" if dest == "travail" else "DCETU"
    totals = {}
    for key, label in (("CODGEO", "residence"), (dest_col, "destination")):
        grouped = data.groupby(key, dropna=False, as_index=False)["flux"].sum()
        grouped = grouped.rename(columns={key: "geocode", "flux": "people_estimated"})
        grouped.insert(1, "year", year)
        grouped["source_year"] = data["source_year"].iat[0]
        grouped["data_status"] = data["data_status"].iat[0]
        totals[label] = float(grouped["people_estimated"].sum())
        grouped.to_csv(target / f"mobilite_{dest}_{label}_{year}.csv",
                       sep=";", index=False, encoding="utf-8-sig")
    original_sum = float(data["flux"].sum())
    for key, total in totals.items():
        if abs(total - original_sum) > max(0.01, abs(original_sum) * 1e-12):
            raise ValueError(f"Échec du contrôle de sommes ({key}) : {total} != {original_sum}")
    print(f"  [OK] {dest} {year} : {len(data):,} flux ; somme={original_sum:,.2f} ; résidence = destination = total")
    print(f"  Fichier : {main_file}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--years", nargs="+", type=int, choices=YEARS, default=list(YEARS))
    parser.add_argument("--dest", choices=("travail", "etude", "both"), default="both")
    parser.add_argument("--proxy-2023", action="store_true", help="Réutiliser explicitement 2023 en 2024/2025 (non observé)")
    parser.add_argument("--no-download", action="store_true", help="Exiger des ZIP déjà présents dans data/raw/mobilite")
    parser.add_argument("--use-gistools", action="store_true", help="Utiliser gistools pour la correspondance département/région")
    args = parser.parse_args()
    georefs = admin_mapping_with_gistools() if args.use_gistools else DEP_TO_REGION
    destinations = DESTS if args.dest == "both" else (args.dest,)
    for year in sorted(set(args.years)):
        for dest in destinations:
            if year > 2023 and not args.proxy_2023:
                print(f"[NON DISPONIBLE] {dest} {year} : données INSEE non publiées ; aucun CSV créé (ajouter --proxy-2023 pour une simulation).")
                continue
            source_year = min(year, 2023)
            try:
                archive = download_zip(source_year, dest, RAW_DIR, allow_download=not args.no_download)
                original = read_zip_csv(archive, source_year, dest)
                data = transform(original, year, dest, geo_map=georefs, data_year=source_year)
                export(data, year, dest, OUT_DIR)
            except Exception as exc:
                print(f"[ERREUR] {dest} {year} : {exc}", file=sys.stderr)
                raise SystemExit(1) from exc
    print("\nTerminé. Pour 2024–2025, aucune observation officielle n'a été inventée.")


if __name__ == "__main__":
    main()
