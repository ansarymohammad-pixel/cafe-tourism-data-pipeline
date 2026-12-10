"""CalcCAFE - Preparation du recensement INSEE POP1A 2022.

Usage Windows depuis le dossier racine du projet :
    python src/population/01_residents_pop1a_2022.py \
        --zip data/raw/population/TD_POP1A_2022_csv.zip

Sorties :
    data/processed/population/2022/residents_2022.csv
    data/processed/population/2022/controle_residents_2022.txt

Convention documentee : les combinaisons sexe / AGEPYR10 absentes des lignes
sources sont interpretees comme 0 ; les lignes avec NB vide restent manquantes.
Les quatre communes dont toutes les NB sont vides restent manquantes,
y compris dans leurs agregats departementaux et regionaux.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import zipfile

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ZIP = ROOT / "data/raw/population/TD_POP1A_2022_csv.zip"
DEFAULT_OUT = ROOT / "data/processed/population/2022"

AGE_GROUPS = {
    "00": "toddler", "03": "kid", "06": "kid", "11": "teenager",
    "18": "young_adults", "25": "adults", "40": "adults", "55": "adults",
    "65": "seniors", "80": "seniors",
}
AGE_ORDER = ["toddler", "kid", "teenager", "young_adults", "adults", "seniors"]
# Les DOM sont exclus ici pour suivre le perimetre metropolitain du projet.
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
}
DEP_TO_REG = {dep: reg for reg, deps in REGIONS.items() for dep in deps.split()}


def load_source(zip_path: Path) -> pd.DataFrame:
    if not zip_path.is_file():
        raise FileNotFoundError(f"ZIP INSEE introuvable : {zip_path}")
    with zipfile.ZipFile(zip_path) as archive:
        matches = [name for name in archive.namelist()
                   if name.upper().endswith("TD_POP1A_2022.CSV")]
        if len(matches) != 1:
            raise ValueError("Le ZIP doit contenir exactement TD_POP1A_2022.csv")
        with archive.open(matches[0]) as stream:
            df = pd.read_csv(stream, sep=";", dtype=str, encoding="utf-8-sig")
    required = {"NIVGEO", "CODGEO", "LIBGEO", "SEXE", "AGEPYR10", "NB"}
    if not required.issubset(df.columns):
        raise ValueError(f"Colonnes manquantes : {sorted(required - set(df.columns))}")
    return df


def check_equal(a: float, b: float, description: str, atol: float = 0.01) -> None:
    if not np.isclose(float(a), float(b), rtol=0.0, atol=atol):
        raise ValueError(f"[ERREUR] {description} : {a} != {b}")


def process(source: pd.DataFrame, out_dir: Path) -> tuple[Path, Path]:
    com = source.loc[source.NIVGEO.eq("COM")].copy()
    com["geocode"] = com.CODGEO.str.strip().str.upper()
    com["department"] = com.geocode.str[:2]
    com = com.loc[com.department.isin(DEP_TO_REG)].copy()
    com["region"] = com.department.map(DEP_TO_REG)

    if com.empty:
        raise ValueError("Aucune commune metropolitaine disponible")
    if com.duplicated(["geocode", "SEXE", "AGEPYR10"]).any():
        raise ValueError("Doublon (commune, sexe, tranche d'age) dans POP1A")
    if not com.SEXE.isin(["1", "2"]).all():
        raise ValueError("Codes de sexe inattendus")
    if not com.AGEPYR10.isin(AGE_GROUPS).all():
        raise ValueError("Codes AGEPYR10 inattendus")

    missing_nb = com.NB.isna() | com.NB.str.strip().eq("")
    com["NB_value"] = pd.to_numeric(com.NB.str.replace(",", ".", regex=False), errors="coerce")
    if (com.NB_value.isna() & ~missing_nb).any():
        raise ValueError("Valeurs NB non numeriques")
    if (com.NB_value.dropna() < 0).any():
        raise ValueError("Effectifs NB negatifs")

    com["age_group"] = com.AGEPYR10.map(AGE_GROUPS)
    com["sex"] = com.SEXE.map({"1": "M", "2": "F"})
    group_cols = ["geocode", "department", "region", "sex", "age_group"]
    aggregation = com.groupby(group_cols, dropna=False).agg(
        residents=("NB_value", "sum"),
        nb_missing=("NB_value", lambda x: int(x.isna().sum())),
    ).reset_index()
    # IMPORTANT : une valeur NB explicitement vide rend le groupe inconnu.
    aggregation.loc[aggregation.nb_missing.gt(0), "residents"] = np.nan

    territories = com[["geocode", "department", "region"]].drop_duplicates()
    complete_index = pd.MultiIndex.from_product(
        [territories.geocode, ["M", "F"], AGE_ORDER],
        names=["geocode", "sex", "age_group"],
    )
    values = aggregation.set_index(["geocode", "sex", "age_group"])["residents"]
    explicit_missing = set(aggregation.loc[aggregation.nb_missing.gt(0)]
                           .set_index(["geocode", "sex", "age_group"]).index)
    missing_combinations = complete_index.difference(values.index)
    # Les combinaisons INSEE non publiees sont supposees egales a zero.
    residents = values.reindex(complete_index, fill_value=0.0)
    for ix in explicit_missing:
        residents.loc[ix] = np.nan
    output_com = residents.rename("residents").reset_index().merge(
        territories, on="geocode", how="left", validate="many_to_one"
    )

    all_parts = []
    com_output = output_com[["geocode", "sex", "age_group", "residents"]].copy()
    com_output["admin_level"] = "COM"
    all_parts.append(com_output)

    for level, geographic_key in [("DEP", "department"), ("REG", "region")]:
        # min_count + compte de NA : garder un niveau incomplet comme incomplet.
        grouped = output_com.groupby([geographic_key, "sex", "age_group"], as_index=False).agg(
            residents=("residents", lambda s: s.sum(min_count=1)),
            n_missing=("residents", lambda s: int(s.isna().sum())),
        )
        grouped.loc[grouped.n_missing.gt(0), "residents"] = np.nan
        grouped = grouped.rename(columns={geographic_key: "geocode"})
        grouped["admin_level"] = level
        all_parts.append(grouped[["geocode", "sex", "age_group", "residents", "admin_level"]])

    result = pd.concat(all_parts, ignore_index=True)
    result.insert(2, "year", 2022)
    result["age_group"] = pd.Categorical(result.age_group, categories=AGE_ORDER, ordered=True)
    rank = pd.CategoricalDtype(categories=["COM", "DEP", "REG"], ordered=True)
    result["admin_level"] = result.admin_level.astype(rank)
    result = result.sort_values(["admin_level", "geocode", "age_group", "sex"])
    result["age_group"] = result.age_group.astype(str)
    result["admin_level"] = result.admin_level.astype(str)
    result = result[["geocode", "admin_level", "year", "age_group", "sex", "residents"]]
    if result.duplicated(["geocode", "admin_level", "year", "age_group", "sex"]).any():
        raise ValueError("Doublon detecte dans la sortie CalcCAFE")

    # Audit : conservation de toutes les valeurs sources observables,
    # meme si des communes / groupes incomplets sont etiquetes NaN.
    observed_source = float(com.NB_value.sum())
    observed_grouped = float(aggregation.loc[aggregation.nb_missing.eq(0), "residents"].sum())
    # Groupes explicitement incomplets pourraient contenir des valeurs connues :
    # les verifier a part sans masquer le manque.
    known_rows_in_incomplete_groups = aggregation.loc[aggregation.nb_missing.gt(0)]
    known_in_incomplete_groups = float(com.merge(
        known_rows_in_incomplete_groups[group_cols], on=group_cols, how="inner"
    ).NB_value.sum()) if not known_rows_in_incomplete_groups.empty else 0.0
    check_equal(observed_source, observed_grouped + known_in_incomplete_groups,
                "conservation des observations source POP1A")
    # Comparaison geographique uniquement pour les groupes dont toutes les
    # communes disposent d'une valeur, sans masquer des territoires incomplets.
    complete_com = output_com.groupby(["sex", "age_group"])["residents"].apply(lambda s: s.notna().all())
    validated = 0
    for (sex, age_group), complete in complete_com.items():
        if not complete:
            continue
        sub = result[(result.sex == sex) & (result.age_group == age_group)]
        a = sub.loc[sub.admin_level.eq("COM"), "residents"].sum()
        b = sub.loc[sub.admin_level.eq("DEP"), "residents"].sum()
        c = sub.loc[sub.admin_level.eq("REG"), "residents"].sum()
        check_equal(a, b, f"{sex}/{age_group}: COM = DEP")
        check_equal(b, c, f"{sex}/{age_group}: DEP = REG")
        validated += 1

    # Chaque departement / region est agregé exclusivement depuis COM ;
    # comparer pour chaque perimetre sans NA, meme si certaines autres zones sont incompletes.
    validated_parent_groups = 0
    for level, key in [("DEP", "department"), ("REG", "region")]:
        base = output_com.groupby([key, "sex", "age_group"]).residents.agg(
            sum_valid=lambda s: s.sum(min_count=1), any_na=lambda s: bool(s.isna().any()))
        actual = result[result.admin_level.eq(level)].set_index(["geocode", "sex", "age_group"]).residents
        for ix, row in base.iterrows():
            if row.any_na:
                if pd.notna(actual.loc[ix]):
                    raise ValueError(f"{level} : valeur incomplete non preservee {ix}")
            else:
                check_equal(actual.loc[ix], row.sum_valid, f"{level} {ix}")
                validated_parent_groups += 1

    out_dir.mkdir(parents=True, exist_ok=True)
    out_csv = out_dir / "residents_2022.csv"
    out_report = out_dir / "controle_residents_2022.txt"
    result.to_csv(out_csv, sep=";", index=False, encoding="utf-8-sig", float_format="%.12f")
    levels = result.groupby("admin_level").geocode.nunique().to_dict()
    nulls = result.groupby("admin_level").residents.apply(lambda s: int(s.isna().sum())).to_dict()
    report = [
        "CONTROLES CAFÉ - RESIDENTS 2022 (POP1A)",
        f"Source : {len(source):,} lignes",
        "Perimetre : France metropolitaine uniquement, ARM exclus, DOM exclus",
        f"Nombre COM / DEP / REG : {levels}",
        f"Valeurs NB sources explicitement manquantes (metro COM) : {int(missing_nb.sum())}",
        f"Combinaisons (commune, sexe, classe INSEE) absentes : NON evaluées ici ;",
        f"combinaisons (commune, sexe, groupe CalcCAFE) non publiees : {len(missing_combinations)}, supposees egales à zero",
        f"Valeurs CalcCAFE manquantes par niveau : {nulls}",
        f"Somme des valeurs NB numeriques dans la source : {observed_source:.6f}",
        "[OK] Conservation des effectifs sources numeriques avant agregration territoriale",
        f"[OK] Comparaisons completes COM=DEP=REG : {validated} combinaisons sexe/groupe globales",
        f"[OK] Controles locaux DEP/REG complets : {validated_parent_groups}",
        "[ATTENTION] Certaines communes ont NB vide ; les valeurs manquantes sont preservees aux niveaux DEP/REG.",
        "[ATTENTION] Combinaisons d'age absentes : convention 0 presumes, à verifier avec la documentation INSEE.",
    ]
    out_report.write_text("\n".join(report) + "\n", encoding="utf-8")
    print("\n".join(report))
    print(f"\nCSV : {out_csv}\nControle : {out_report}")
    return out_csv, out_report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zip", type=Path, default=DEFAULT_ZIP)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    process(load_source(args.zip), args.output_dir)


if __name__ == "__main__":
    main()
