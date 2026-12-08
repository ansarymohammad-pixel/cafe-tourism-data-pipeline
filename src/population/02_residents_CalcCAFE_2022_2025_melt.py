"""CalcCAFÉ — résidents 2022–2025, sources INSEE POP1A / POP1.

2022 : TD_POP1A_2022_csv.zip (format long, POP1A / AGEPYR10).
2023 : TD_POPULATION_AGESEX_PRINC_2023_xlsx.zip (format large, onglet COM,
       converti par pandas.melt() en blocs pour limiter la mémoire).
2024–2025 : pas d'observation âge/sexe disponible au 30/11/2026 ;
       proxy 2023 UNIQUEMENT avec --proxy-2023, et clairement étiqueté.

Dossier d'entrée : data/raw/population/
Sorties : data/processed/population/{year}/residents_{year}.csv
          data/processed/population/{year}/controle_residents_{year}.txt

Commandes :
 python src/population/01_residents_CalcCAFE_2022_2025_melt.py --years 2022 2023
 python src/population/01_residents_CalcCAFE_2022_2025_melt.py --years 2022 2023 2024 2025 --proxy-2023
"""
from __future__ import annotations
import argparse
from io import BytesIO
from pathlib import Path
import re
import sys
import zipfile
import xml.etree.ElementTree as ET

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RAW = ROOT / 'data' / 'raw' / 'population'
DEFAULT_OUT = ROOT / 'data' / 'processed' / 'population'
MONTHS = None
AGE_ORDER = ['toddler','kid','teenager','young_adults','adults','seniors']
AGE_MAP_2022 = {'00':'toddler','03':'kid','06':'kid','11':'teenager',
                '18':'young_adults','25':'adults','40':'adults','55':'adults',
                '65':'seniors','80':'seniors'}
REGIONS = {
 '11':'75 77 78 91 92 93 94 95','24':'18 28 36 37 41 45',
 '27':'21 25 39 58 70 71 89 90','28':'14 27 50 61 76',
 '32':'02 59 60 62 80','44':'08 10 51 52 54 55 57 67 68 88',
 '52':'44 49 53 72 85','53':'22 29 35 56',
 '75':'16 17 19 23 24 33 40 47 64 79 86 87',
 '76':'09 11 12 30 31 32 34 46 48 65 66 81 82',
 '84':'01 03 07 15 26 38 42 43 63 69 73 74',
 '93':'04 05 06 13 83 84','94':'2A 2B'}
DEP_TO_REG = {dep:reg for reg,deps in REGIONS.items() for dep in deps.split()}
NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'


def age_group(age: int) -> str:
    if age <= 2: return 'toddler'
    if age <= 10: return 'kid'
    if age <= 17: return 'teenager'
    if age <= 24: return 'young_adults'
    if age <= 64: return 'adults'
    return 'seniors'


def equal(a, b, title, tol=0.01):
    if not np.isclose(float(a),float(b),atol=tol,rtol=0):
        raise ValueError(f'[ÉCHEC SOMMES] {title}: {a} != {b}')


def metropolitan(code: str) -> bool:
    return str(code).strip().upper()[:2] in DEP_TO_REG


def source_2022(path:Path):
    if not path.is_file(): raise FileNotFoundError(path)
    with zipfile.ZipFile(path) as ar:
        matches = [n for n in ar.namelist() if Path(n).name.lower()=='td_pop1a_2022.csv']
        if len(matches)!=1: raise ValueError('TD_POP1A_2022.csv absent/ambigu dans le ZIP')
        with ar.open(matches[0]) as f:
            frame = pd.read_csv(f,sep=';',dtype=str,encoding='utf-8-sig')
    required={'NIVGEO','CODGEO','SEXE','AGEPYR10','NB'}
    if not required.issubset(frame): raise ValueError(f'POP1A colonnes manquantes: {required-set(frame)}')
    c=frame.loc[frame.NIVGEO.eq('COM')].copy()
    c['geocode']=c.CODGEO.str.strip().str.upper()
    c=c[c.geocode.map(metropolitan)].copy()  # ARM et DOM exclus
    if c.duplicated(['geocode','SEXE','AGEPYR10']).any(): raise ValueError('Doublons POP1A')
    if not c.SEXE.isin(['1','2']).all() or not c.AGEPYR10.isin(AGE_MAP_2022).all():
        raise ValueError('SEXE ou AGEPYR10 inattendus')
    c['residents']=pd.to_numeric(c.NB.str.replace(',','.',regex=False),errors='coerce')
    invalid=c.residents.isna() & c.NB.notna() & c.NB.str.strip().ne('')
    if invalid.any() or (c.residents.dropna()<0).any(): raise ValueError('NB invalide/négatif')
    c['sex']=c.SEXE.map({'1':'M','2':'F'})
    c['age_group']=c.AGEPYR10.map(AGE_MAP_2022)
    grouping=['geocode','sex','age_group']
    ag=c.groupby(grouping,as_index=False).agg(
       residents=('residents',lambda x:x.sum(min_count=1)),
       missing=('residents',lambda x:x.isna().sum()))
    ag.loc[ag.missing.gt(0),'residents']=np.nan
    territories=sorted(c.geocode.unique())
    index=pd.MultiIndex.from_product([territories,['M','F'],AGE_ORDER],names=grouping)
    existing=ag.set_index(grouping)['residents']
    absent=index.difference(existing.index)
    vals=existing.reindex(index,fill_value=0.).rename('residents').reset_index()
    # A source row explicitly missing is unknown; an absent combination is assumed zero.
    # The latter is documented and must not be confused with an observed zero.
    return vals, {'source_rows':len(c),'source_missing':int(c.residents.isna().sum()),
                  'absent_groups_assumed_zero':len(absent),
                  'source_numeric_total':float(c.residents.sum()),
                  'source_numeric_grouped':float(c.groupby(grouping).residents.sum().sum())}


def xml_cell(c,strings):
    if c.attrib.get('t')=='inlineStr':
        el=c.find(f'{NS}is')
        return ''.join(el.itertext()) if el is not None else ''
    v=c.find(f'{NS}v')
    if v is None: return None
    if c.attrib.get('t')=='s': return strings[int(v.text)]
    return v.text


def excel_com_rows(outer: Path):
    """Stream only COM from the nested XLSX; do not load the huge workbook into memory."""
    if not outer.is_file(): raise FileNotFoundError(outer)
    with zipfile.ZipFile(outer) as archive:
        matches=[n for n in archive.namelist() if n.lower().endswith('.xlsx')]
        if len(matches)!=1: raise ValueError('ZIP 2023 doit contenir un seul XLSX')
        with zipfile.ZipFile(BytesIO(archive.read(matches[0]))) as workbook:
            # Verified on attached TD_POP1_2023.xlsx: COM -> xl/worksheets/sheet3.xml.
            names = ET.fromstring(workbook.read('xl/workbook.xml'))
            sheets=names.find(f'{NS}sheets')
            com_sheet=next((s for s in sheets if s.attrib.get('name')=='COM'),None)
            if com_sheet is None: raise ValueError('Onglet COM absent du XLSX 2023')
            rel_id=com_sheet.attrib.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')
            relationships=ET.fromstring(workbook.read('xl/_rels/workbook.xml.rels'))
            target=next((r.attrib['Target'] for r in relationships if r.attrib['Id']==rel_id),None)
            if not target: raise ValueError('Relation feuille COM absente')
            path='xl/'+target.lstrip('/') if not target.startswith('/xl/') else target.lstrip('/')
            strings=[]
            if 'xl/sharedStrings.xml' in workbook.namelist():
                root=ET.fromstring(workbook.read('xl/sharedStrings.xml'))
                strings=[''.join(t.itertext()) for t in root]
            with workbook.open(path) as stream:
                context=ET.iterparse(stream,events=('start','end'))
                _,root=next(context)
                for event,element in context:
                    if event=='end' and element.tag==f'{NS}row':
                        cells={re.match(r'[A-Z]+',c.attrib['r']).group():xml_cell(c,strings)
                               for c in element.findall(f'{NS}c')}
                        ri=int(element.attrib['r'])
                        yield ri,cells
                        root.clear()


def excel_col_number(label):
    i=0
    for letter in label: i=i*26+ord(letter)-64
    return i


def source_2023(path:Path,blocksize=450):
    gen=excel_com_rows(path)
    first=next(gen,None)
    if first is None or first[0]!=1: raise ValueError('En-tête COM attendu en ligne 1')
    _,headers=first
    if headers.get('A')!='Code géographique' or headers.get('B')!='Libellé géographique':
        raise ValueError('En-têtes géographiques 2023 inattendus')
    cols={}
    for col,name in headers.items():
        if col in ('A','B'): continue
        match=re.fullmatch(r'(Homme|Femme)\s+(\d+)\s+ans?',str(name).strip().replace('\n',' '))
        # The final age class can be "100 ans ou plus".
        if match is None:
            match=re.fullmatch(r'(Homme|Femme)\s+(100)\s+ans?\s+ou\s+plus',str(name).strip().replace('\n',' '))
        if match is None: raise ValueError(f'Colonne âge imprévue: {col} -> {name!r}')
        sex='M' if match.group(1)=='Homme' else 'F'
        age=int(match.group(2))
        cols[col]=(sex,age)
    if len(cols)!=202 or len(set(cols.values()))!=202:
        raise ValueError(f'202 colonnes âge-sexe attendues; obtenu {len(cols)}')
    buffers=[];pieces=[];rowcount=0;source_missing=0;sum_seen=0.
    codes=set()
    def flush():
        nonlocal source_missing,sum_seen
        if not buffers: return
        wide=pd.DataFrame(buffers)
        # pandas.melt transforms one 2023 wide row into 202 age/sex rows.
        long=wide.melt(id_vars=['geocode'],value_vars=list(cols),var_name='source_col',value_name='raw')
        long['sex']=long.source_col.map(lambda x:cols[x][0])
        long['age_group']=long.source_col.map(lambda x:age_group(cols[x][1]))
        s=long.raw.astype('string').str.strip()
        numeric=pd.to_numeric(s.str.replace(',','.',regex=False),errors='coerce')
        bad=s.notna() & s.ne('') & numeric.isna()
        if bad.any() or numeric.dropna().lt(0).any():raise ValueError('Cellule de population invalide dans POP1 2023')
        long['residents']=numeric.astype(float)
        source_missing += int(numeric.isna().sum())
        sum_seen += float(numeric.sum())
        grouped=long.groupby(['geocode','sex','age_group'],as_index=False).agg(
            residents=('residents',lambda s:s.sum(min_count=1)),
            missing=('residents',lambda s:s.isna().sum()))
        grouped.loc[grouped.missing.gt(0),'residents']=np.nan
        pieces.append(grouped[['geocode','sex','age_group','residents']])
        buffers.clear()
    for ri,record in gen:
        code=str(record.get('A') or '').strip().upper()
        if not code or not metropolitan(code):continue
        if code in codes: raise ValueError(f'Doublon de commune 2023: {code}')
        codes.add(code)
        buffers.append({'geocode':code,**{c:record.get(c) for c in cols}})
        rowcount+=1
        if len(buffers)>=blocksize:flush()
    flush()
    if not pieces:raise ValueError('Aucune ligne métropolitaine dans POP1 2023')
    data=pd.concat(pieces,ignore_index=True)
    if data.duplicated(['geocode','sex','age_group']).any():raise ValueError('Doublon 2023 après melt')
    if data.groupby('geocode').size().ne(12).any():raise ValueError('Six classes × deux sexes attendus par commune')
    return data,{'source_rows':rowcount,'source_missing':source_missing,
                 'absent_groups_assumed_zero':0,'source_numeric_total':sum_seen,
                 'source_numeric_grouped':float(data.residents.sum())}


def consolidate(com:pd.DataFrame, year:int,source_year:int,status:str,stats:dict,output:Path):
    com=com[['geocode','sex','age_group','residents']].copy()
    com['geocode']=com.geocode.astype(str).str.upper().str.strip()
    if com.duplicated(['geocode','sex','age_group']).any():raise ValueError('Doublon COM')
    for v in ['M','F']:
        if not com.sex.eq(v).any():raise ValueError('Sexe manquant')
    if set(com.age_group.unique())!=set(AGE_ORDER):raise ValueError('Classes âge incorrectes')
    com['department']=com.geocode.str[:2]
    com['region']=com.department.map(DEP_TO_REG)
    if com.region.isna().any():raise ValueError('Code région manquant')
    com['admin_level']='COM'
    parts=[com[['geocode','admin_level','sex','age_group','residents']]]
    validations=0
    for level,col in [('DEP','department'),('REG','region')]:
        agg=com.groupby([col,'sex','age_group'],as_index=False).agg(
             residents=('residents',lambda s:s.sum(min_count=1)),
             missing=('residents',lambda s:s.isna().sum()))
        agg.loc[agg.missing.gt(0),'residents']=np.nan
        agg=agg.rename(columns={col:'geocode'})
        agg['admin_level']=level
        parts.append(agg[['geocode','admin_level','sex','age_group','residents']])
        validations+=int(agg.missing.eq(0).sum())
    out=pd.concat(parts,ignore_index=True)
    out.insert(2,'year',year)
    out['source_year']=source_year
    out['data_status']=status
    out=out[['geocode','admin_level','year','age_group','sex','residents','source_year','data_status']]
    if out.duplicated(['geocode','admin_level','year','age_group','sex']).any():raise ValueError('Doublon sortie')
    rank={'COM':0,'DEP':1,'REG':2}
    out['sort_level']=out.admin_level.map(rank)
    out['sort_age']=out.age_group.map({a:i for i,a in enumerate(AGE_ORDER)})
    out=out.sort_values(['sort_level','geocode','sort_age','sex']).drop(columns=['sort_level','sort_age'])
    levels=out.groupby('admin_level').geocode.nunique().to_dict()
    if levels.get('DEP')!=96 or levels.get('REG')!=13:raise ValueError(f'Géographie attendue 96 DEP / 13 REG, obtenu {levels}')
    # Compare source vs grouped only if no missing; otherwise a known partial source total is retained as partial.
    if stats.get('source_missing',0)==0:
        equal(stats['source_numeric_total'],float(com.residents.sum()),f'{year} : source vs COM')
        for level in ['DEP','REG']:
            equal(float(com.residents.sum()),float(out.loc[out.admin_level.eq(level),'residents'].sum()),f'{year}: COM vs {level}')
    missing=out.groupby('admin_level').residents.apply(lambda s:int(s.isna().sum())).to_dict()
    output.mkdir(parents=True,exist_ok=True)
    dest=output/f'residents_{year}.csv'
    report=output/f'controle_residents_{year}.txt'
    out.to_csv(dest,sep=';',index=False,encoding='utf-8-sig',float_format='%.12f')
    msg=[f'CalcCAFÉ | Résidents {year}',f'Source : {source_year} — {status}',
         f'Communes / départements / régions : {levels}',
         f'Valeurs source manquantes : {stats["source_missing"]}',
         f'Combinaisons source absentes supposées 0 (uniquement POP1A 2022) : {stats["absent_groups_assumed_zero"]}',
         f'Valeurs manquantes dans les sorties : {missing}',
         f'Contrôles d’agrégation locale DEP/REG complets : {validations}',
         'Les agrégations DEP/REG sont calculées à partir des communes ; les NA sont propagés.',
         '[OK] Pas de doublons de clés; géographie contrôlée (96 DEP, 13 REG).',
         'Contrôle global source = COM = DEP = REG : '+('OK' if stats['source_missing']==0 else 'NON CERTIFIABLE : valeurs manquantes'),
         '2024–2025 : valeurs 2023 réutilisées comme PROXY, sans prétention de mesure 2024/2025.' if status.startswith('PROXY') else 'Millésime observé.',
         'Différence de géographie de référence entre POP1A 2022 et POP1 2023 : harmonisation non réalisée.']
    report.write_text('\n'.join(msg)+'\n',encoding='utf-8')
    print('\n'.join(msg));print(f'→ {dest}\n→ {report}\n')
    return dest,report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--years',nargs='+',type=int,default=[2022,2023],choices=[2022,2023,2024,2025])
    p.add_argument('--proxy-2023',action='store_true',help='Autorise explicitement les proxies 2023 pour 2024/2025')
    p.add_argument('--raw-dir',type=Path,default=DEFAULT_RAW)
    p.add_argument('--output-dir',type=Path,default=DEFAULT_OUT)
    args=p.parse_args()
    years=sorted(set(args.years))
    if any(y>=2024 for y in years) and not args.proxy_2023:
        p.error('Pour 2024/2025, ajouter --proxy-2023 (données réelles par âge/sexes indisponibles).')
    cache={}
    for year in years:
        srcyear=min(year,2023)
        if srcyear not in cache:
            if srcyear==2022:
                path=args.raw_dir/'TD_POP1A_2022_csv.zip'
                cache[srcyear]=source_2022(path)
            else:
                path=args.raw_dir/'TD_POPULATION_AGESEX_PRINC_2023_xlsx.zip'
                cache[srcyear]=source_2023(path)
        data,stats=cache[srcyear]
        status='OBSERVE' if year==srcyear else 'PROXY_2023_NON_OBSERVE'
        consolidate(data,year,srcyear,status,stats,args.output_dir/str(year))

if __name__=='__main__':
    main()
