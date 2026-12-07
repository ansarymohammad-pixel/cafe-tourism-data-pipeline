"""CalcCAFÉ — assemblage touristique 2022–2025 avec 4 onglets :
MARCHAND, NON_MARCHAND, CONTROLES, CONTROLES_GEO.

La qualité est calculée sur les mêmes données que les exports, sans les modifier.
Les valeurs communales marchandes sont des ESTIMATIONS, le non-marchand est
un SCÉNARIO EXPLORATOIRE quand la source 52 est utilisée.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import csv
import math
import pandas as pd
try:
    import xlsxwriter
except ImportError as exc:
    raise SystemExit('Installer XlsxWriter : python -m pip install XlsxWriter') from exc

ROOT = Path(__file__).resolve().parents[2]
PROCESSED = ROOT / 'data/processed/tourisme'
LEGACY = ROOT / 'src/data/processed/tourisme'
FINAL = ROOT / 'data/final/tourisme'
YEARS = (2022, 2023, 2024, 2025)
MONTHS = ('january', 'february', 'march', 'april', 'may', 'june',
          'july', 'august', 'september', 'october', 'november', 'december')
CATEGORIES = {'MARCHAND': ('hotel_nights', 'camping_nights', 'other_nights'),
              'NON_MARCHAND': ('family_nights', 'secondary_residence')}


def expected_columns(types):
    fields = ['geocode', 'admin_level']
    for label in types:
        prefix = f'{label}_nights' if label != 'secondary_residence' else label
        fields.extend([f'{prefix}_year'] + [f'{prefix}_{m}' for m in MONTHS])
    return fields

M_COLS = expected_columns(('hotel', 'camping', 'other'))
N_COLS = expected_columns(('family', 'secondary_residence'))
ANNUAL = {'hotel_nights_year': 'nuites_hotels_estimees',
          'camping_nights_year': 'nuites_campings_estimees',
          'other_nights_year': 'nuites_autres_estimees'}


def read_csv_auto(path):
    with path.open('r', encoding='utf-8-sig', newline='') as f:
        header = f.readline()
        if not header.strip():
            raise ValueError(f'En-tête CSV vide : {path}')
        delimiter = ';' if header.count(';') > header.count(',') else ','
        f.seek(0)
        rd = csv.DictReader(f, delimiter=delimiter)
        columns = list(rd.fieldnames or [])
        if len(columns) < 2:
            raise ValueError(f'CSV mal séparé : {path}')
        rows = list(rd)
        if any(None in r for r in rows):
            raise ValueError(f'Lignes avec trop de colonnes : {path}')
        return columns, rows


def number(value):
    s = str(value if value is not None else '').strip()
    if not s or s.lower() in ('nan', 'null', 'none', '<na>'):
        return None
    try:
        n = float(s.replace(',', '.'))
        return n if math.isfinite(n) else None
    except ValueError:
        return None


def geo(value, level):
    code = str(value).strip().upper()
    if level == 'COM' and code.isdigit():
        return code.zfill(5)
    if level in ('DEP', 'REG') and code.isdigit():
        return code.zfill(2)
    return code


def normalise(rows, cols):
    result, seen = [], set()
    for r in rows:
        level = str(r.get('admin_level', '')).strip().upper()
        if level not in ('COM', 'DEP', 'REG'):
            raise ValueError(f'admin_level incorrect : {level}')
        code = geo(r.get('geocode', ''), level)
        if not code:
            raise ValueError('geocode manquant')
        key = (level, code)
        if key in seen:
            raise ValueError(f'Doublon : {key}')
        seen.add(key)
        clean = {'geocode': code, 'admin_level': level}
        for col in cols[2:]:
            raw = r.get(col, '')
            n = number(raw)
            if raw is not None and str(raw).strip() not in ('', 'nan') and n is None:
                raise ValueError(f'Valeur non numérique : {col} = {raw!r}')
            clean[col] = n
        result.append(clean)
    rank = {'COM': 0, 'DEP': 1, 'REG': 2}
    result.sort(key=lambda x: (rank[x['admin_level']], x['geocode']))
    return result


def camping_profiles():
    """Profils INSEE camping avril-septembre par année et région."""
    source = ROOT / 'data/raw/tourisme/frequentation_brut.csv'
    if not source.is_file():
        raise FileNotFoundError(f'Source INSEE introuvable : {source}')
    cols = ['GEO', 'FREQ', 'TIME_PERIOD', 'ACTIVITY', 'TOUR_MEASURE',
            'TOUR_RESID', 'UNIT_LOC_RANKING', 'HOTEL_STA', 'EQUIP',
            'OBS_VALUE_NIVEAU', 'OBS_STATUS', 'UNIT_MULT', 'SEASONALITY']
    raw = pd.read_csv(source, usecols=cols, dtype=str, low_memory=False)
    mask = (raw['FREQ'].eq('M') & raw['ACTIVITY'].eq('I553') &
            raw['TOUR_MEASURE'].eq('NIGHT_SPENT') &
            raw['TOUR_RESID'].eq('_T') &
            raw['UNIT_LOC_RANKING'].eq('_T') &
            raw['HOTEL_STA'].eq('_T') & raw['EQUIP'].eq('_Z') &
            raw['SEASONALITY'].eq('_Z') &
            raw['OBS_STATUS'].isin(['A', 'P']) &
            raw['TIME_PERIOD'].str.fullmatch(r'202[2-5]-(0[4-9])', na=False) &
            raw['GEO'].str.contains(r'-REG-', na=False))
    raw = raw.loc[mask].copy()
    raw['region'] = raw['GEO'].str.extract(r'-REG-(\d{2})$', expand=False)
    raw['annee'] = raw['TIME_PERIOD'].str[:4].astype(int)
    raw['mois'] = raw['TIME_PERIOD'].str[-2:].astype(int)
    raw['valeur'] = (pd.to_numeric(raw['OBS_VALUE_NIVEAU'], errors='coerce') *
                     10 ** pd.to_numeric(raw['UNIT_MULT'], errors='coerce'))
    profiles = {}
    for (year, region), group in raw.groupby(['annee', 'region']):
        if (set(group['mois']) != set(range(4, 10)) or
                group['mois'].duplicated().any() or
                group['valeur'].isna().any() or
                (group['valeur'] < 0).any() or group['valeur'].sum() <= 0):
            continue
        weights = group.set_index('mois')['valeur'] / group['valeur'].sum()
        profiles[(year, region)] = {month: float(weights[month]) for month in range(4, 10)}
    return profiles


def marchand(year, profiles):
    path = PROCESSED / str(year) / f'tourisme_marchand_mensuel_com_dep_reg_{year}.csv'
    if not path.is_file():
        raise FileNotFoundError(f'Exécuter le script 53 : {path}')
    columns, src = read_csv_auto(path)
    required = {'geocode', 'admin_level', 'code_departement', 'code_region', *ANNUAL.values()}
    required.update(c for c in M_COLS[2:] if c not in ANNUAL and not c.startswith('camping_nights_'))
    if not required.issubset(columns):
        raise ValueError(f'Colonnes marchandes manquantes : {sorted(required - set(columns))}')
    data = []
    for r in src:
        row = {'geocode': r['geocode'], 'admin_level': r['admin_level'],
               **{col: r.get(ANNUAL.get(col, col), '') for col in M_COLS[2:]}}
        data.append((row, r))
    rows = normalise([r for r, original in data], M_COLS)
    originals = {(str(x.get('admin_level', '')).strip().upper(),
                  geo(x.get('geocode', ''), str(x.get('admin_level', '')).strip().upper())): x
                 for _, x in data}
    for row in rows:
        if row['admin_level'] != 'COM':
            continue
        orig = originals[('COM', row['geocode'])]
        annual = row['camping_nights_year']
        monthcols = [f'camping_nights_{m}' for m in MONTHS]
        if annual is None:
            for col in monthcols:
                row[col] = None
            continue
        if annual < 0:
            raise ValueError(f'Camping négatif : {row["geocode"]}')
        region = geo(orig['code_region'], 'REG')
        weights = profiles.get((year, region))
        if not weights:
            raise ValueError(f'Profil INSEE camping absent : {year} région {region}')
        # Hors avril-septembre : zéro alloué, pas zéro observé.
        for i, col in enumerate(monthcols, start=1):
            row[col] = annual * weights[i] if 4 <= i <= 9 else 0.0
    com = [r for r in rows if r['admin_level'] == 'COM']
    maps = {}
    for level in ('DEP', 'REG'):
        group = {}
        geo_column = 'code_departement' if level == 'DEP' else 'code_region'
        for row in com:
            orig = originals[('COM', row['geocode'])]
            key = geo(orig[geo_column], level)
            group.setdefault(key, []).append(row)
        maps[level] = group
    monthcols = [f'camping_nights_{m}' for m in MONTHS]
    for row in rows:
        level = row['admin_level']
        if level == 'COM':
            continue
        members = maps[level].get(row['geocode'], [])
        for col in monthcols:
            if not members or any(member[col] is None for member in members):
                row[col] = None
            else:
                row[col] = sum(member[col] for member in members)
        if row['camping_nights_year'] is not None and all(row[col] is not None for col in monthcols):
            if abs(sum(row[col] for col in monthcols) - row['camping_nights_year']) > 0.01:
                raise ValueError(f'Conservation camping impossible : {year} {level} {row["geocode"]}')
    count = sum(1 for r in rows if r['admin_level'] == 'COM' and r['camping_nights_april'] is not None)
    print(f'  [OK] Camping : {count:,} communes renseignées ; COM -> DEP -> REG')
    return rows


def source_non_marchand(year):
    scenario = PROCESSED / str(year) / f'scenario_non_marchand_com_dep_reg_{year}.csv'
    if scenario.is_file():
        cols, records = read_csv_auto(scenario)
        expected = {'geocode', 'admin_level', *N_COLS[2:], 'scenario',
                    'hypothese_geographique', 'hypothese_mensuelle'}
        if not expected.issubset(cols):
            raise ValueError(f'Scénario 52 incomplet : {sorted(expected - set(cols))}')
        if not records or any(r.get('scenario') != 'EXPLORATOIRE_NON_VALIDE' for r in records):
            raise ValueError('Source 52 non identifiée comme scénario exploratoire')
        return normalise(records, N_COLS), True, scenario
    filename = f'CAFE_TOURISME_{year}_NON_MARCHAND_V2.csv'
    for path in (LEGACY / str(year) / filename, PROCESSED / str(year) / filename):
        if not path.is_file():
            continue
        columns, rows = read_csv_auto(path)
        if {'geocode', 'admin_level', *N_COLS[2:]}.issubset(columns):
            if any(number(r.get('family_nights_year')) is not None or
                   number(r.get('secondary_residence_year')) is not None for r in rows):
                return normalise(rows, N_COLS), True, path
    path = PROCESSED / str(year) / f'cles_non_marchandes_com_dep_reg_{year}.csv'
    if not path.is_file():
        raise FileNotFoundError(f'Clés non marchandes absentes : {path}')
    _, rows = read_csv_auto(path)
    return normalise(rows, N_COLS), False, path


def administrative_links(year):
    """Rattachements réels du millésime tirés de l'étape 53 (aucune inférence par préfixe)."""
    source = PROCESSED / str(year) / f'tourisme_marchand_mensuel_com_dep_reg_{year}.csv'
    columns, records = read_csv_auto(source)
    needed = {'geocode', 'admin_level', 'code_departement', 'code_region'}
    if not needed.issubset(columns):
        raise ValueError(f'Rattachements géographiques absents : {sorted(needed-set(columns))}')
    mapping = {}
    for r in records:
        level = str(r['admin_level']).strip().upper()
        code = geo(r['geocode'], level)
        dep = geo(r['code_departement'], 'DEP') if r.get('code_departement') else ''
        reg = geo(r['code_region'], 'REG') if r.get('code_region') else ''
        if level == 'COM':
            if not dep or not reg:
                raise ValueError(f'Rattachement manquant : {year} COM {code}')
            key = ('COM', code)
            if key in mapping and mapping[key] != (reg, dep):
                raise ValueError(f'Rattachements contradictoires : {year} COM {code}')
            mapping[key] = (reg, dep)
            dep_key = ('DEP', dep)
            if dep_key in mapping and mapping[dep_key] != (reg, dep):
                raise ValueError(f'Département dans plusieurs régions : {dep}')
            mapping[dep_key] = (reg, dep)
            mapping[('REG', reg)] = (reg, '')
    return mapping


def enriched_columns(cols):
    return cols[:2] + ['ADM1', 'ADM2'] + cols[2:]


def enriched_rows(rows, mapping, year, kind):
    out = []
    missing = set()
    for row in rows:
        level, code = row['admin_level'], row['geocode']
        if level == 'REG':
            reg, dep = code, ''
        elif (level, code) in mapping:
            reg, dep = mapping[(level, code)]
        else:
            # Ne jamais inventer la région d'un département ou d'une commune.
            reg, dep = '', code if level == 'DEP' else ''
            missing.add((level, code))
        out.append({**row, 'ADM1': reg, 'ADM2': dep})
    if missing:
        print(f'  [ATTENTION ADM] {year} {kind}: {len(missing)} rattachement(s) non déterminés; ADM laissé vide.')
    return out


def export_csv(year, kind, cols, rows, mapping):
    dest = FINAL / str(year) / f'CAFE_TOURISME_{year}_{kind}_V2.csv'
    dest.parent.mkdir(parents=True, exist_ok=True)
    fields = enriched_columns(cols)
    enriched = enriched_rows(rows, mapping, year, kind)
    with dest.open('w', newline='', encoding='utf-8-sig') as f:
        wr = csv.DictWriter(f, fieldnames=fields, delimiter=';')
        wr.writeheader()
        wr.writerows(enriched)
    return dest


def add_sheet(wb, name, cols, rows, mapping, year, unvalidated=False):
    ws = wb.add_worksheet(name)
    ws.set_tab_color('#D97706' if unvalidated else '#177E89')
    ws.freeze_panes(1, 4)
    ws.set_row(0, 38)
    ws.set_column(0, 0, 15)
    ws.set_column(1, 1, 14)
    ws.set_column(2, 3, 12)
    fields = enriched_columns(cols)
    ws.set_column(4, len(fields)-1, 20)
    h = wb.add_format({'bold': True, 'font_color': '#FFFFFF',
                       'bg_color': '#92400E' if unvalidated else '#16324F',
                       'text_wrap': True, 'valign': 'vcenter',
                       'border': 1, 'border_color': '#CBD5E1'})
    code_fmt = wb.add_format({'num_format': '@'})
    num_fmt = wb.add_format({'num_format': '#,##0.00'})
    label_fmt = wb.add_format({})
    for c, name_ in enumerate(fields):
        ws.write_string(0, c, name_, h)
    if unvalidated:
        ws.write_comment(0, 4,
            'SCÉNARIO EXPLORATOIRE NON VALIDÉ : les nuitées non marchandes ne sont pas des mesures INSEE.')
    for idx, row in enumerate(enriched_rows(rows, mapping, year, name), start=1):
        ws.write_string(idx, 0, row['geocode'], code_fmt)
        ws.write_string(idx, 1, row['admin_level'], label_fmt)
        for c, code_col in ((2, 'ADM1'), (3, 'ADM2')):
            if row[code_col]:
                ws.write_string(idx, c, row[code_col], code_fmt)
        for c, col in enumerate(cols[2:], start=4):
            v = row.get(col)
            if v is not None:
                ws.write_number(idx, c, v, num_fmt)
    ws.autofilter(0, 0, len(rows), len(fields)-1)
    return ws


def _status(n, missing):
    return 'INCOMPLET' if n == 0 or missing else 'OK'


def measure(rows, prefix):
    """Contrôles globaux ; n'invente aucune valeur pour données manquantes."""
    annual = f'{prefix}_year'
    data = defaultdict(list)
    bad_month, missing_month, max_delta = 0, 0, 0.0
    months = [f'{prefix}_{m}' for m in MONTHS]
    for r in rows:
        data[r['admin_level']].append(r.get(annual))
        a = r.get(annual)
        values = [r.get(m) for m in months]
        if a is None or any(v is None for v in values):
            missing_month += 1
        else:
            delta = abs(sum(values)-a)
            max_delta = max(max_delta, delta)
            if delta > max(.01, 1e-9*abs(a)):
                bad_month += 1
    aggregates, metrics = {}, {}
    for level in ('COM','DEP','REG'):
        vals = data[level]
        available = sum(v is not None for v in vals)
        missing = len(vals)-available
        total = sum(v for v in vals if v is not None) if vals and not missing else None
        aggregates[level] = total
        metrics[level] = (len(vals),available,missing,total)
    comparisons = []
    for a,b in (('COM','DEP'),('DEP','REG'),('COM','REG')):
        x,y = aggregates[a],aggregates[b]
        delta = (x-y) if x is not None and y is not None else None
        status = ('INDETERMINE' if delta is None else
                  ('OK' if abs(delta) <= max(.01,1e-9*max(abs(x),abs(y))) else 'ECART'))
        comparisons.append((f'{a} vs {b}',delta,status))
    monthly_status = ('ECART' if bad_month else ('INCOMPLET' if missing_month else 'OK'))
    return metrics, comparisons, (bad_month,missing_month,max_delta,monthly_status)


def add_quality_sheet(wb, year, marchand_rows, non_marchand_rows, non_marchand_unvalidated=True):
    ws = wb.add_worksheet('CONTROLES')
    ws.set_tab_color('#2563EB')
    ws.hide_gridlines(2)
    ws.freeze_panes(5, 2)
    ws.set_landscape()
    ws.fit_to_pages(1, 0)
    ws.set_column('A:A', 18)
    ws.set_column('B:B', 25)
    ws.set_column('C:C', 19)
    ws.set_column('D:F', 17)
    ws.set_column('G:G', 21)
    ws.set_column('H:H', 18)
    ws.set_column('I:I', 20)
    title = wb.add_format({'bold':True,'font_size':17,'font_color':'#FFFFFF', 'bg_color':'#12385D'})
    sub = wb.add_format({'font_color':'#35556F','italic':True,'text_wrap':True})
    head = wb.add_format({'bold':True,'font_color':'#FFFFFF','bg_color':'#205A87', 'text_wrap':True,'border':1})
    normal = wb.add_format({'font_color':'#23384A','bottom':1,'bottom_color':'#E3EAF1'})
    numeric = wb.add_format({'num_format':'#,##0.00','font_color':'#23384A','bottom':1,'bottom_color':'#E3EAF1'})
    percent = wb.add_format({'num_format':'0.0%','font_color':'#23384A','bottom':1,'bottom_color':'#E3EAF1'})
    green = wb.add_format({'bold':True,'font_color':'#166534','bg_color':'#DCFCE7'})
    amber = wb.add_format({'bold':True,'font_color':'#92400E','bg_color':'#FEF3C7'})
    red = wb.add_format({'bold':True,'font_color':'#991B1B','bg_color':'#FEE2E2'})
    ws.merge_range('A1:I2',f'CalcCAFÉ | QUALITÉ DES DONNÉES TOURISME {year}',title)
    ws.set_row(0,24)
    ws.merge_range('A3:I3', 'Contrôle interne des données générées ; pas une validation externe des totaux INSEE.', sub)
    headers=('Type','Indicateur','Niveau','Territoires','Disponibles','Manquantes','Taux manquant','Total si complet','Statut')
    for c,h in enumerate(headers):ws.write(4,c,h,head)
    ws.set_row(4,32)
    summaries=[]
    row=5
    for kind,values in (('MARCHAND',marchand_rows),('NON_MARCHAND',non_marchand_rows)):
        for prefix in CATEGORIES[kind]:
            metrics, comparisons, monthly = measure(values,prefix)
            summaries.append((kind,prefix,comparisons,monthly))
            for level in ('COM','DEP','REG'):
                n,available,missing,total=metrics[level]
                fields=(kind,prefix,level,n,available,missing,missing/n if n else 1,total,_status(n,missing))
                for c,v in enumerate(fields):
                    fmt=(percent if c==6 else numeric if c==7 else green if c==8 and v=='OK' else amber if c==8 else normal)
                    if v is None: ws.write_blank(row,c,None,fmt)
                    elif isinstance(v,(int,float)): ws.write_number(row,c,v,fmt)
                    else:ws.write_string(row,c,str(v),fmt)
                row+=1
    row+=2
    ws.merge_range(row,0,row,8,'CONSERVATION DES SOMMES : COM / DEP / REG ET 12 MOIS',head)
    row+=1
    for c,h in enumerate(('Type','Indicateur','Contrôle','Écart / max','Statut','','','','')):
        ws.write(row,c,h,head)
    row+=1
    for kind,prefix,comparisons,monthly in summaries:
        for check,delta,status in comparisons:
            vals=(kind,prefix,check,delta,status)
            for c,v in enumerate(vals):
                fmt=numeric if c==3 else green if c==4 and v=='OK' else red if c==4 and v=='ECART' else amber if c==4 else normal
                if v is None:ws.write_blank(row,c,None,fmt)
                elif isinstance(v,(int,float)):ws.write_number(row,c,v,fmt)
                else:ws.write_string(row,c,str(v),fmt)
            row+=1
        bad,miss,delta,status=monthly
        vals=(kind,prefix,'12 mois vs annuel',delta,status)
        for c,v in enumerate(vals):
            fmt=numeric if c==3 else green if c==4 and v=='OK' else red if c==4 and v=='ECART' else amber if c==4 else normal
            if isinstance(v,(int,float)):ws.write_number(row,c,v,fmt)
            else:ws.write_string(row,c,str(v),fmt)
        ws.write(row,5,f'{bad} écarts ; {miss} lignes incomplètes',normal)
        row+=1
    row+=2
    ws.merge_range(row,0,row,8,'PROVENANCE ET LIMITES',head)
    row+=1
    notes=[
        'MARCHAND : nuitées communales estimées par allocation de données territoriales INSEE selon les capacités.',
        'CAMPINGS : données et profil de haute saison ; les zéros hors saison sont des montants non alloués, pas des observations.',
        ('NON MARCHAND : scénario exploratoire NON VALIDÉ ; ne pas présenter comme mesure officielle.'
          if non_marchand_unvalidated else 'NON MARCHAND : valeurs absentes ou provenance à confirmer.'),
        'Un total est laissé vide dès qu’une des valeurs d’un niveau manque ; aucun zéro de remplacement.',
        'COM/DEP/REG : contrôle global ; un contrôle local par département exige le référentiel géographique complet.',
        'Les ratios de manquants portent sur les lignes présentes, sans garantir l’exhaustivité du COG.'
    ]
    for note in notes:
        ws.merge_range(row,0,row,8,note,sub)
        ws.set_row(row,23)
        row+=1
    return ws



def _geo_controls(year, merchant_rows):
    """Contrôles par DEP/REG, à partir des rattachements du script 53.

    Ne confond pas donnée manquante et zéro. Les sommes communales sont
    comparées à la ligne DEP/REG du même millésime et catégorie.
    """
    source = PROCESSED / str(year) / f'tourisme_marchand_mensuel_com_dep_reg_{year}.csv'
    columns, raw = read_csv_auto(source)
    needed = {'geocode', 'admin_level', 'code_departement', 'code_region'}
    if not needed.issubset(columns):
        raise ValueError(f'Script 53 : rattachements absents : {sorted(needed-set(columns))}')
    maps = {}
    for r in raw:
        if r['admin_level'].strip().upper() != 'COM':
            continue
        code = geo(r['geocode'], 'COM')
        if code in maps:
            raise ValueError(f'Doublon de commune dans la source 53 : {code}')
        dep = geo(r['code_departement'], 'DEP')
        reg = geo(r['code_region'], 'REG')
        if not dep or not reg:
            raise ValueError(f'Rattachement absent : commune {code}')
        maps[code] = (dep, reg)

    lookup = {(r['admin_level'], r['geocode']): r for r in merchant_rows}
    communes = [r for r in merchant_rows if r['admin_level'] == 'COM']
    if set(r['geocode'] for r in communes) != set(maps):
        raise ValueError('Les communes marchandes du classeur ne correspondent pas au fichier 53')

    # Un département doit être rattaché à une seule région.
    dep_to_reg = {}
    for dep, reg in maps.values():
        if dep in dep_to_reg and dep_to_reg[dep] != reg:
            raise ValueError(f'Département {dep} affecté à deux régions')
        dep_to_reg[dep] = reg

    result = []
    for prefix in CATEGORIES['MARCHAND']:
        annual = f'{prefix}_year'
        for level in ('DEP', 'REG'):
            positions = {}
            for row in communes:
                dep, reg = maps[row['geocode']]
                key = dep if level == 'DEP' else reg
                positions.setdefault(key, []).append(row)
            observed = {code for lvl, code in lookup if lvl == level}
            # Include orphan DEP/REG rows as well: otherwise they disappear from QA.
            for code in sorted(set(positions) | observed):
                members = positions.get(code, [])
                values = [m.get(annual) for m in members]
                missing = sum(v is None for v in values)
                sum_com = (sum(values) if members and missing == 0 else None)
                target = lookup.get((level, code))
                ref = target.get(annual) if target is not None else None
                diff = sum_com - ref if sum_com is not None and ref is not None else None
                tol = max(0.01, 1e-9 * max(abs(sum_com or 0), abs(ref or 0)))
                status = ('SANS_COMMUNES' if not members else
                          'COMMUNES_MANQUANTES' if missing else
                          'TERRITOIRE_ABSENT' if target is None else
                          'TOTAL_ABSENT' if ref is None else
                          'OK' if abs(diff) <= tol else 'ECART')
                result.append(dict(annee=year, type='MARCHAND', categorie=prefix,
                                   niveau=level, territoire=code, communes=len(members),
                                   communes_manquantes=missing, somme_com=sum_com,
                                   total_niveau=ref, ecart=diff, statut=status))
    return result


def add_geo_sheet(wb, year, marchand_rows):
    """Tableau d'audit géographique détaillé, figé à la dernière exécution de 54."""
    entries = _geo_controls(year, marchand_rows)
    ws = wb.add_worksheet('CONTROLES_GEO')
    ws.set_tab_color('#0E7490')
    ws.hide_gridlines(2)
    ws.freeze_panes(5, 5)
    ws.set_column('A:A', 13)
    ws.set_column('B:B', 14)
    ws.set_column('C:C', 23)
    ws.set_column('D:E', 15)
    ws.set_column('F:G', 21)
    ws.set_column('H:J', 22)
    title = wb.add_format({'bold': True, 'font_size': 16, 'font_color': '#FFFFFF', 'bg_color': '#12385D'})
    sub = wb.add_format({'italic': True, 'font_color': '#36556D'})
    head = wb.add_format({'bold': True, 'font_color': '#FFFFFF', 'bg_color': '#205A87', 'border':1, 'text_wrap':True})
    normal = wb.add_format({'font_color':'#23384A', 'bottom':1, 'bottom_color':'#E3EAF1'})
    num = wb.add_format({'num_format':'#,##0.00', 'font_color':'#23384A', 'bottom':1, 'bottom_color':'#E3EAF1'})
    ok = wb.add_format({'bold': True, 'font_color':'#166534', 'bg_color':'#DCFCE7'})
    warn = wb.add_format({'bold': True, 'font_color':'#92400E', 'bg_color':'#FEF3C7'})
    err = wb.add_format({'bold': True, 'font_color':'#991B1B', 'bg_color':'#FEE2E2'})
    ws.merge_range('A1:K2', f'CalcCAFÉ | CONTRÔLES GÉOGRAPHIQUES {year}', title)
    ws.merge_range('A3:K3', 'Nuitées marchandes estimées : somme des communes vs total DEP ou REG. Valeurs absentes = contrôle indéterminé.',sub)
    fields = ['Année', 'Tourisme', 'Indicateur', 'Niveau', 'Code territoire',
              'Communes', 'Communes sans valeur', 'Somme COM (si complète)',
              'Total DEP/REG', 'Écart', 'Statut']
    # Eleven columns (A:K); adjust range and widths.
    ws.set_column('K:K', 23)
    ws.merge_range('A4:K4', 'Le contrôle porte sur les communes présentes dans le script 53 ; exhaustivité COG externe non vérifiée.', sub)
    for j, field in enumerate(fields):
        ws.write(4, j, field, head)
    ws.autofilter(4, 0, 4+len(entries), 10)
    for i, d in enumerate(entries, start=5):
        vals = [d['annee'], d['type'], d['categorie'], d['niveau'], d['territoire'],
                d['communes'], d['communes_manquantes'], d['somme_com'],
                d['total_niveau'], d['ecart'], d['statut']]
        for j, v in enumerate(vals):
            fmt = (ok if j == 10 and v == 'OK' else
                   err if j == 10 and v == 'ECART' else
                   warn if j == 10 else
                   num if j in (7,8,9) else normal)
            if v is None:
                ws.write_blank(i,j,None,fmt)
            elif j in (1,2,3,4,10):
                ws.write_string(i,j,str(v),fmt)
            elif isinstance(v, (int,float)):
                ws.write_number(i,j,v,fmt)
            else:
                ws.write_string(i,j,str(v),fmt)
    counts = {}
    for d in entries:
        counts[d['statut']] = counts.get(d['statut'], 0)+1
    print(f'  [GEO {year}] '+', '.join(f'{k}={v}' for k,v in sorted(counts.items())))
    return entries


def main():
    FINAL.mkdir(parents=True,exist_ok=True)
    profiles = camping_profiles()
    for year in YEARS:
        print(f'\n=== CAFÉ {year} ===')
        m = marchand(year,profiles)
        nm,unvalidated,source = source_non_marchand(year)
        if unvalidated:
            print(f'  [ATTENTION] NON_MARCHAND : SCÉNARIO EXPLORATOIRE NON VALIDÉ : {source}')
        else:
            print('  [ATTENTE] NON_MARCHAND : pas de nuitées allouables ; colonnes vides.')
        mapping = administrative_links(year)
        dest = FINAL / f'CAFE_TOURISME_{year}.xlsx'
        with xlsxwriter.Workbook(str(dest), {'constant_memory': True}) as wb:
            add_sheet(wb,'MARCHAND',M_COLS,m,mapping,year)
            add_sheet(wb,'NON_MARCHAND',N_COLS,nm,mapping,year,unvalidated)
            add_quality_sheet(wb,year,m,nm,unvalidated)
            add_geo_sheet(wb,year,m)
        export_csv(year,'MARCHAND',M_COLS,m,mapping)
        export_csv(year,'NON_MARCHAND',N_COLS,nm,mapping)
        print(f'  [OK] {dest} | MARCHAND {len(m):,} lignes | NON_MARCHAND {len(nm):,} lignes')
    print('\nTerminé : 4 onglets par classeur (MARCHAND, NON_MARCHAND, CONTROLES, CONTROLES_GEO).')

if __name__ == '__main__':
    main()
