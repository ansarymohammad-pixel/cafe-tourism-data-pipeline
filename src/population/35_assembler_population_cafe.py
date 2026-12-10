"""CalcCAFE — Assemblage population 2022–2025 (sans tourisme).

Base: data/processed/population/{year}/residents_{year}.csv (COM/DEP/REG, âge, sexe).
Sources optionnelles explicites (réglables en CLI):
  --workforce chemin.csv  (doit contenir age_group + sex et indicateur workforce)
  --students chemin.csv   (doit contenir age_group + sex et indicateur students)
  --retirees chemin.csv   (optionnel, uniquement pour --retirees-method pop5)

Mode retraite par défaut : assimilation exploratoire des résidents seniors aux
retraités estimés (2022–2025). Ce n'est pas une observation INSEE.
L'option --retirees-method pop5 rétablit la jointure POP5 stricte.

Les colonnes d'âge et de sexe DOIVENT coïncider exactement avec les résidents.
Une source à grain territorial seul ne peut PAS être jointe à âge/sexe sans duplication :
le script la refuse. Les totaux retraités 15+ sont exportés SÉPARÉMENT.

Sorties, par défaut, data/final/population/ :
  CAFE_POPULATION_2022_2025.csv
  CAFE_RETRAITES_TOTAUX_15PLUS_2022_2025.csv (si mode pop5 et fichier présent)
  CAFE_POPULATION_CONTROLES_2022_2025.csv
  CAFE_POPULATION_SOURCES_2022_2025.csv

Usage : python src/population/35_assembler_population_cafe.py --inspect
        python src/population/35_assembler_population_cafe.py
        python src/population/35_assembler_population_cafe.py --workforce ... --students ...
        python src/population/35_assembler_population_cafe.py --retirees-method pop5 --confirm-seniors-65plus
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
PROCESSED = ROOT / "data" / "processed" / "population"
FINAL = ROOT / "data" / "final" / "population"
YEARS = (2022, 2023, 2024, 2025)
KEY = ["geocode", "admin_level", "year", "age_group", "sex"]
RET_TOTAL_KEY = ["geocode", "admin_level", "year", "sex"]
LEVELS = {"COM", "DEP", "REG"}
AGE_GROUPS = {"toddler", "kids", "teenagers", "young adults", "adults", "seniors"}
# Explicit synonyms seen in CalcCAFE exports; do not infer age cutoffs here.
AGE_ALIASES = {
    "toddler": "toddler", "toddlers": "toddler",
    "kid": "kids", "kids": "kids", "child": "kids", "children": "kids",
    "teenager": "teenagers", "teenagers": "teenagers",
    "young_adult": "young adults", "young_adults": "young adults",
    "young adult": "young adults", "young adults": "young adults",
    "adult": "adults", "adults": "adults",
    "senior": "seniors", "seniors": "seniors",
}
SEX_MAP = {"1": "M", "2": "F", "MALE": "M", "FEMALE": "F", "H": "M", "M": "M", "F": "F"}
DELIM = ";"


def read_csv(path: Path) -> pd.DataFrame:
    if not path.is_file():
        raise FileNotFoundError(f"Source absente : {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        first = handle.readline()
    sep = ";" if first.count(";") > first.count(",") else ","
    df = pd.read_csv(path, sep=sep, dtype=str, encoding="utf-8-sig", low_memory=False)
    df.columns = df.columns.str.strip()
    if df.columns.duplicated().any():
        raise ValueError(f"Colonnes en double dans {path}")
    return df


def num(s: pd.Series, desc: str) -> pd.Series:
    txt = s.astype("string").str.strip().str.replace(" ", "", regex=False)
    txt = txt.str.replace("\u00a0", "", regex=False).str.replace(",", ".", regex=False)
    values = pd.to_numeric(txt, errors="coerce")
    invalid = txt.notna() & txt.ne("") & values.isna()
    if invalid.any():
        raise ValueError(f"{desc} : {int(invalid.sum())} nombres non reconnus (ex. {txt[invalid].iloc[0]!r})")
    if values.lt(0).any():
        raise ValueError(f"{desc} : valeurs négatives")
    return values


def geo(value: str, level: str) -> str | None:
    if pd.isna(value):
        return None
    s = str(value).strip().upper()
    if "-" in s and s.rsplit("-", 1)[-1]:
        s = s.rsplit("-", 1)[-1]
    if level == "COM":
        if s.isdigit() and len(s) <= 5:
            s = s.zfill(5)
        return s if re.fullmatch(r"(?:[0-9]{5}|2[AB][0-9]{3})", s) else None
    if level in ("DEP", "REG"):
        if s.isdigit() and len(s) <= 2:
            s = s.zfill(2)
        return s if re.fullmatch(r"(?:[0-9]{2}|2[AB])", s) else None
    return None


def normalize(df: pd.DataFrame, path: Path, keys: list[str] = KEY) -> pd.DataFrame:
    missing = set(keys) - set(df.columns)
    if missing:
        raise ValueError(f"{path.name} : clés manquantes {sorted(missing)}; colonnes={list(df.columns)}")
    df = df.copy()
    df["admin_level"] = df["admin_level"].astype("string").str.strip().str.upper()
    if not df["admin_level"].isin(LEVELS).all():
        raise ValueError(f"{path.name} : niveau hors COM/DEP/REG")
    df["geocode"] = [geo(v, lvl) for v, lvl in zip(df["geocode"], df["admin_level"])]
    if df["geocode"].isna().any():
        raise ValueError(f"{path.name} : géocodes invalides")
    df["year"] = pd.to_numeric(df["year"], errors="raise").astype(int)
    if not df["year"].isin(YEARS).all():
        raise ValueError(f"{path.name} : années hors 2022–2025")
    if "age_group" in keys:
        raw_age = df["age_group"].astype("string").str.strip().str.lower()
        raw_age = raw_age.str.replace(r"\s+", " ", regex=True)
        df["age_group"] = raw_age.map(AGE_ALIASES).fillna(raw_age)
        if df["age_group"].isna().any() or df["age_group"].eq("").any():
            raise ValueError(f"{path.name} : groupe d'âge vide")
        # Never silently equate POP5 classes to resident classes.
        invalid = sorted(set(df["age_group"].dropna()) - AGE_GROUPS -
                         {f"pop5_{k:03d}" for k in range(15, 65, 5)})
        if invalid:
            raise ValueError(f"{path.name} : catégories d'âge non reconnues : {invalid}")
    if "sex" in keys:
        df["sex"] = df["sex"].astype("string").str.strip().str.upper().map(SEX_MAP)
        if df["sex"].isna().any():
            raise ValueError(f"{path.name} : sexe autre que M/F")
    if df.duplicated(keys).any():
        dup = df.loc[df.duplicated(keys, keep=False), keys].head(3).to_dict("records")
        raise ValueError(f"{path.name} : doublons de clé {keys}: {dup}")
    return df


def source_residents(folder: Path) -> tuple[pd.DataFrame, list[dict]]:
    frames, trace = [], []
    for year in YEARS:
        path = folder / str(year) / f"residents_{year}.csv"
        df = normalize(read_csv(path), path)
        if "residents" not in df:
            raise ValueError(f"{path.name} : colonne residents absente")
        if not df["year"].eq(year).all():
            raise ValueError(f"{path.name} : année incohérente")
        if not df["age_group"].isin(AGE_GROUPS).all():
            raise ValueError(f"{path.name} : classes d'âge inconnues : {sorted(set(df['age_group'])-AGE_GROUPS)}")
        df["residents"] = num(df["residents"], f"{path.name}/residents")
        for col in ("source_year", "data_status"):
            df[f"residents_{col}"] = df[col] if col in df else pd.NA
        frames.append(df[KEY + ["residents", "residents_source_year", "residents_data_status"]])
        trace.append({"indicator": "residents", "file": str(path), "rows": len(df), "method": "BASE_POP1A"})
    all_df = pd.concat(frames, ignore_index=True)
    if all_df.duplicated(KEY).any():
        raise ValueError("Résidents : doublons interannuels")
    return all_df, trace


def choose_file(folder: Path, explicit: Path | None, indicator: str) -> Path | None:
    if explicit is not None:
        return explicit
    preferred = {
        "workforce": ["actifs_occ_2022_2025.csv", "actifs_occ_2022_2025(1).csv"],
        "students": ["students_age_sexe_ESTIME_2022_2025.csv"],
    }
    for filename in preferred[indicator]:
        candidate = folder / filename
        if candidate.is_file():
            return candidate
    patterns = {
        "workforce": ["workforce*age*sexe*.csv", "workforce*age*sex*.csv", "workforce*2022*2025*.csv", "actifs*age*sexe*.csv"],
        "students": ["students*age*sexe*.csv", "students*age*sex*.csv", "students*2022*2025*.csv"],
    }
    candidates = sorted({p for pattern in patterns[indicator] for p in folder.rglob(pattern) if p.is_file()})
    # Ambiguity is NOT resolved by guessing; explicit --workforce/--students required.
    if len(candidates) > 1:
        raise ValueError(f"Plusieurs fichiers pour {indicator} : {[str(x) for x in candidates]}. "
                         f"Préciser --{indicator} CHEMIN")
    return candidates[0] if candidates else None


def check_subset(df: pd.DataFrame, residents: pd.DataFrame, path: Path) -> None:
    keys = residents[KEY].drop_duplicates()
    presence = df[KEY].merge(keys, on=KEY, how="left", indicator=True, validate="one_to_one")
    if presence["_merge"].eq("left_only").any():
        bad = presence.loc[presence["_merge"].eq("left_only"), KEY].head(4).to_dict("records")
        raise ValueError(f"{path.name}: lignes hors de la grille des résidents, exemple {bad}. "
                         "Ne pas réaffecter arbitrairement les groupes d'âge.")


def indicator_source(path: Path, indicator: str, residents: pd.DataFrame) -> pd.DataFrame:
    raw = read_csv(path)
    # This is intentionally strict: do not duplicate territorial totals to each age/sex row.
    value_names = [indicator]
    if indicator == "workforce":
        value_names += ["workforce_residence", "actifs", "active_population"]
    elif indicator == "students":
        value_names += ["etudiants", "students_estimes"]
    column = next((name for name in value_names if name in raw.columns), None)
    if column is None:
        raise ValueError(f"{path.name} : indicateur {indicator} absent, colonnes : {list(raw.columns)}")
    df = normalize(raw, path)
    df[indicator] = num(df[column], f"{path.name}/{column}")
    check_subset(df, residents, path)
    quality = [c for c in ("source_year", "data_status", "status", "method") if c in df.columns]
    output = df[KEY + [indicator] + quality].copy()
    output = output.rename(columns={c: f"{indicator}_{c}" for c in quality})
    return output


def retiree_source(path: Path, residents: pd.DataFrame) -> pd.DataFrame:
    df = normalize(read_csv(path), path)
    if "retirees" not in df:
        raise ValueError(f"{path.name} : colonne retirees absente")
    # POP5 ages (pop5_015...pop5_060) do NOT correspond to resident age groups.
    # Only the POP5 seniors=65+ definition can be attached to a seniors row,
    # conditional on the resident seniors definition really being 65+.
    df = df[df["age_group"].eq("seniors")].copy()
    df["retirees"] = num(df["retirees"], f"{path.name}/retirees")
    check_subset(df, residents, path)
    quality = [c for c in ("retirees_source_year", "retirees_status", "method") if c in df.columns]
    out = df[KEY + ["retirees"] + quality].copy()
    out = out.rename(columns={"method": "retirees_method"})
    return out


def report_control(df: pd.DataFrame) -> pd.DataFrame:
    records = []
    measures = ["residents", "workforce", "students", "retirees"]
    for (year, level), group in df.groupby(["year", "admin_level"], sort=True):
        row = {"year": year, "admin_level": level,
               "rows": len(group), "territories": group["geocode"].nunique(),
               "duplicate_keys": int(group.duplicated(KEY).sum())}
        for col in measures:
            row[f"{col}_available"] = int(group[col].notna().sum())
            row[f"{col}_missing"] = int(group[col].isna().sum())
        seniors = group[group["age_group"].eq("seniors")]
        both = seniors["retirees"].notna() & seniors["residents"].notna()
        row["retirees65_exceed_seniors"] = int((seniors.loc[both, "retirees"] >
                                                    seniors.loc[both, "residents"] + 0.01).sum())
        records.append(row)
    return pd.DataFrame(records)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--processed", type=Path, default=PROCESSED)
    parser.add_argument("--out-dir", type=Path, default=FINAL)
    parser.add_argument("--workforce", type=Path, help="CSV exact d'actifs, âge/sexe")
    parser.add_argument("--students", type=Path, help="CSV exact des étudiants, âge/sexe")
    parser.add_argument("--retirees", type=Path, help="CSV détaillé du script 33, pour le mode pop5")
    parser.add_argument("--retirees-method", choices=["seniors-proxy", "pop5"],
                        default="seniors-proxy",
                        help="seniors-proxy = estimation par résidents seniors (défaut) ; pop5 = source INSEE")
    parser.add_argument("--inspect", action="store_true", help="Afficher les schémas sans assembler")
    parser.add_argument("--confirm-seniors-65plus", action="store_true",
                        help="Confirme que la catégorie seniors des résidents signifie exactement 65+ ; requis pour la jointure POP5 065")
    args = parser.parse_args()

    residents, trace = source_residents(args.processed)
    output = residents.copy()
    for name in ("workforce", "students"):
        path = choose_file(args.processed, getattr(args, name), name)
        if path is None:
            print(f"[ABSENT] {name} : colonne laissée vide ; indiquer --{name} FICHIER")
            output[name] = float("nan")
            trace.append({"indicator": name, "file": "", "rows": 0, "method": "SOURCE_ABSENTE"})
            continue
        print(f"[LECTURE] {name} : {path}")
        if args.inspect:
            print(f"  Colonnes : {read_csv(path).columns.tolist()}")
            output[name] = float("nan")
            continue
        src = indicator_source(path, name, residents)
        output = output.merge(src, on=KEY, how="left", validate="one_to_one")
        trace.append({"indicator": name, "file": str(path), "rows": len(src), "method": "JOIN_KEY_STRICTE"})

    if args.retirees_method == "seniors-proxy":
        # Hypothèse simple et explicite : aucune requalification en statistique observée.
        # La valeur est sur la ligne seniors uniquement ; autres âges restent manquants.
        output["retirees"] = pd.Series(pd.NA, index=output.index, dtype="Float64")
        senior_mask = output["age_group"].eq("seniors")
        output.loc[senior_mask, "retirees"] = output.loc[senior_mask, "residents"]
        output["retirees_status"] = pd.NA
        output.loc[senior_mask, "retirees_status"] = "ESTIMATION_NON_VALIDEE"
        output["retirees_method"] = pd.NA
        output.loc[senior_mask, "retirees_method"] = "ASSIMILATION_RESIDENTS_SENIORS"
        output["retirees_source_year"] = pd.NA
        output.loc[senior_mask, "retirees_source_year"] = output.loc[senior_mask, "residents_source_year"]
        trace.append({"indicator": "retirees", "file": "residents_{year}.csv",
                      "rows": int(senior_mask.sum()), "method": "ASSIMILATION_RESIDENTS_SENIORS_NON_VALIDEE"})
        print("[ESTIMATION] Retraités assimilés aux résidents seniors (2022–2025).")
        print("[ATTENTION] Approximation non validée ; pas une observation INSEE POP5.")
    else:
        rpath = args.retirees or (args.processed / "retirees_2022_2025.csv")
        if rpath.is_file():
            print(f"[LECTURE] retirees : {rpath}")
            if args.inspect:
                print(f"  Colonnes : {read_csv(rpath).columns.tolist()}")
                output["retirees"] = float("nan")
            elif not args.confirm_seniors_65plus:
                print("[CADRAGE A VERIFIER] POP5 065 = 65+ ; confirmer que residents.age_group=seniors = 65+.")
                print("[CADRAGE A VERIFIER] Retraités laissés vides dans la table, pour éviter une jointure 55+/65+.")
                output["retirees"] = float("nan")
                trace.append({"indicator": "retirees", "file": str(rpath), "rows": 0,
                              "method": "NON_JOINT_DEFINITION_SENIORS_65PLUS_NON_CONFIRMEE"})
            else:
                src = retiree_source(rpath, residents)
                output = output.merge(src, on=KEY, how="left", validate="one_to_one")
                trace.append({"indicator": "retirees", "file": str(rpath), "rows": len(src),
                              "method": "POP5_65PLUS_SEULEMENT_DEFINITION_CONFIRMEE"})
        else:
            output["retirees"] = float("nan")
            trace.append({"indicator": "retirees", "file": "", "rows": 0, "method": "SOURCE_ABSENTE"})

    if args.inspect:
        print("\n[INSPECT] Résidents :", len(residents), "lignes")
        print("[INSPECT] Groupes d'âge :", sorted(residents["age_group"].unique()))
        print("[INSPECT] Aucun fichier écrit ; utiliser --workforce/--students si besoin.")
        return

    for col in ("residents", "workforce", "students", "retirees"):
        if col not in output.columns:
            output[col] = float("nan")
    if output.duplicated(KEY).any():
        raise ValueError("Résultat final : doublons de clés")
    # Do NOT fill blanks with zero. These indicators overlap and must never be summed together.
    output = output.sort_values(["year", "admin_level", "geocode", "age_group", "sex"], kind="stable")
    controls = report_control(output)
    if controls["retirees65_exceed_seniors"].sum() > 0:
        print("[ATTENTION] Certaines valeurs POP5 65+ dépassent les résidents seniors. Examiner les millésimes.")
    args.out_dir.mkdir(parents=True, exist_ok=True)
    output.to_csv(args.out_dir / "CAFE_POPULATION_2022_2025.csv", sep=DELIM,
                  index=False, encoding="utf-8-sig", float_format="%.5f")
    controls.to_csv(args.out_dir / "CAFE_POPULATION_CONTROLES_2022_2025.csv", sep=DELIM,
                    index=False, encoding="utf-8-sig")
    pd.DataFrame(trace).to_csv(args.out_dir / "CAFE_POPULATION_SOURCES_2022_2025.csv",
                                sep=DELIM, index=False, encoding="utf-8-sig")
    totals = args.processed / "retirees_totaux_15plus_2022_2025.csv"
    if args.retirees_method == "pop5" and totals.is_file():
        table = normalize(read_csv(totals), totals, RET_TOTAL_KEY)
        if "retirees_total_15plus" not in table:
            raise ValueError("Totaux retraités : colonne attendue retirees_total_15plus absente")
        table["retirees_total_15plus"] = num(table["retirees_total_15plus"], "retirees_total_15plus")
        table.to_csv(args.out_dir / "CAFE_RETRAITES_TOTAUX_15PLUS_2022_2025.csv",
                     sep=DELIM, index=False, encoding="utf-8-sig")
    print(f"[OK] Table population : {len(output):,} lignes → {args.out_dir}")
    print("[OK] Contrôles et provenance écrits. Les colonnes manquantes restent vides.")
    print("[NOTE] Les retraités en mode seniors-proxy sont des ESTIMATIONS NON VALIDÉES.")
    print("[NOTE] Le tourisme reste dans une table séparée, à joindre au niveau territoire+année.")


if __name__ == "__main__":
    main()
