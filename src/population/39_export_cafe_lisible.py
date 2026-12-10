#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CalcCAFE : transforme le gros CSV unique du script 38 en Excel lisible.

Usage : python src/population/39_export_cafe_lisible.py
        python src/population/39_export_cafe_lisible.py --level COM --geocode 26362

Excel : synthese annuelle et detail par age/sexe, sans dupliquer les nuitées.
N'utilise pas tout le CSV en RAM (lecture en streaming). Dépendance : openpyxl.
"""
from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_INPUT = ROOT / 'data/final/CAFE_TABLEAU_UNIQUE_2022_2025.csv'
DEFAULT_OUTPUT = ROOT / 'data/final/CAFE_TABLEAU_PRESENTATION.xlsx'
METRICS = ('residents', 'workforce', 'students', 'retirees')
TOUR = ('hotel_nights_year', 'camping_nights_year', 'other_nights_year',
        'family_nights_year', 'secondary_residence_year')
DETAIL_COLS = ('geocode','admin_level','year','age_group','sex',*METRICS)
SUMMARY_COLS = ('geocode','admin_level','year',*METRICS,'tourists_year',
                *TOUR,'students_place_of_study','residents_status',
                'workforce_status','students_status','retirees_status','tourists_status',
                'note')


def number(v):
    if v is None or str(v).strip() == '':
        return None
    try:
        return float(str(v).replace(',', '.'))
    except ValueError as exc:
        raise ValueError(f'Effectif numérique invalide : {v!r}') from exc


def geo(v, lev):
    s = str(v).strip().upper()
    if s.isdigit():
        return s.zfill(5 if lev == 'COM' else 2)
    return s


def status_bucket(raw, metric, value):
    if value is None:
        return 'NON DISPONIBLE'
    if metric == 'retirees':
        return 'ESTIMÉ NON VALIDÉ'  # hypothèse = résidents seniors du script 35
    candidates = (
        'residents_data_status' if metric == 'residents' else f'{metric}_data_status',
        f'{metric}_status', 'data_status'
    )
    text = ' '.join(str(raw.get(k) or '') for k in candidates).upper()
    if 'NON_VALIDE' in text or 'ESTIME' in text or 'ESTIMATION' in text:
        return 'ESTIMÉ NON VALIDÉ'
    if 'PROXY' in text or 'REPORT' in text:
        return 'PROXY'
    if 'OBSERV' in text:
        return 'OBSERVÉ'
    return 'À VÉRIFIER'


def load(path, levels, selected_code):
    summaries = {}
    details = []
    nrows = 0
    with path.open('r', newline='', encoding='utf-8-sig') as f:
        header = f.readline()
        f.seek(0)
        dialect = ';' if header.count(';') >= header.count(',') else ','
        reader = csv.DictReader(f, delimiter=dialect)
        needed = set(DETAIL_COLS) | {'record_type'}
        if not needed.issubset(reader.fieldnames or []):
            raise ValueError(f'Colonnes obligatoires manquantes : {sorted(needed-set(reader.fieldnames or []))}')
        for r in reader:
            nrows += 1
            lev = str(r.get('admin_level','')).strip().upper()
            if lev not in levels:
                continue
            code = geo(r.get('geocode',''), lev)
            if selected_code and code != geo(selected_code,lev):
                continue
            yr = int(r['year'])
            key = (lev, code, yr)
            if key not in summaries:
                summaries[key] = {
                    'sum': defaultdict(float), 'present': defaultdict(int),
                    'status': defaultdict(set), 'tour': None, 'n_dem': 0
                }
            obj = summaries[key]
            rt = r.get('record_type','').strip().upper()
            if rt == 'DEMOGRAPHIE':
                obj['n_dem'] += 1
                row = [code,lev,yr,str(r.get('age_group','')),str(r.get('sex',''))]
                for m in METRICS:
                    v = number(r.get(m))
                    row.append(v)
                    if v is not None:
                        obj['sum'][m] += v
                        obj['present'][m] += 1
                        obj['status'][m].add(status_bucket(r,m,v))
                details.append(row)
            elif rt == 'TERRITOIRE_TOTAL':
                if obj['tour'] is not None:
                    raise ValueError(f'Doublon TERRITOIRE_TOTAL : {key}')
                obj['tour'] = r
            else:
                raise ValueError(f'Type de ligne inconnu : {rt}')
    print(f'[LECTURE] {nrows:,} lignes analysées, {len(summaries):,} territoires-années sélectionnés')
    return summaries, details


def overall_status(obj, metric):
    if not obj['present'][metric]:
        return 'NON DISPONIBLE'
    s=obj['status'][metric]
    if 'ESTIMÉ NON VALIDÉ' in s: return 'ESTIMÉ NON VALIDÉ'
    if 'PROXY' in s: return 'PROXY'
    if 'À VÉRIFIER' in s: return 'À VÉRIFIER'
    if len(s)==1: return next(iter(s))
    return 'MIXTE'


def summary_rows(summaries):
    rows=[]
    for (lev,code,year),v in sorted(summaries.items()):
        tour=v['tour'] or {}
        values={m: round(v['sum'][m],4) if v['present'][m] else None for m in METRICS}
        tvals=[number(tour.get(x)) for x in ('tourists_year',*TOUR,'students_place_of_study')]
        # Ne PAS fabriquer de total si la source ne l'a pas fourni.
        note=[]
        if not v['tour']: note.append('Tourisme/établissements absents')
        if v['present']['students']: note.append('Étudiants âge/sexe estimés')
        if v['present']['retirees']: note.append('Retraités = seniors (hypothèse)')
        if tvals[0] is not None: note.append('Tourisme : total mixte, camping haute saison')
        rows.append([code,lev,year,*[values[m] for m in METRICS],*tvals,
                     *[overall_status(v,m) for m in METRICS],
                     tour.get('tourists_status') or 'NON DISPONIBLE',
                     '; '.join(note)])
    return rows


def create_sheet(wb,name,columns,rows,tab):
    ws=wb.create_sheet(name)
    ws.sheet_properties.tabColor=tab
    ws.append(list(columns))
    for row in rows:
        ws.append(row)
    header_fill=PatternFill('solid',fgColor='183A5B')
    for cell in ws[1]:
        cell.fill=header_fill
        cell.font=Font(name='Aptos',color='FFFFFF',bold=True,size=11)
        cell.alignment=Alignment(wrap_text=True,vertical='center')
    ws.row_dimensions[1].height=31
    ws.freeze_panes='D2' if name.startswith('SYNTHESE') else 'F2'
    ws.auto_filter.ref=ws.dimensions
    widths={'geocode':14,'admin_level':12,'year':10,'age_group':18,'sex':9,
            'note':58,'students_place_of_study':23}
    for i,c in enumerate(columns,1):
        ws.column_dimensions[get_column_letter(i)].width=widths.get(c,21 if 'status' in c else 17)
    for i, row in enumerate(ws.iter_rows(min_row=2),2):
        if i%2==0:
            for cell in row:
                cell.fill=PatternFill('solid',fgColor='F1F6FA')
        row[0].number_format='@' # preserves leading zero (Python string)
        for cell,heading in zip(row, columns):
            if heading in METRICS or heading.endswith('_year') or heading=='students_place_of_study':
                cell.number_format='#,##0.00;[Red](#,##0.00);–'
            if heading.endswith('_status'):
                text=str(cell.value or '')
                if 'ESTIM' in text or 'VALID' in text: cell.font=Font(color='9C2424',bold=True)
                elif 'OBSERV' in text: cell.font=Font(color='176C43',bold=True)
                elif 'PROXY' in text: cell.font=Font(color='995E00',bold=True)
    ws.sheet_view.showGridLines=False
    ws.sheet_properties.pageSetUpPr.fitToPage=True
    return ws


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',type=Path,default=DEFAULT_INPUT)
    p.add_argument('--output',type=Path,default=DEFAULT_OUTPUT)
    p.add_argument('--level',choices=['DEP','REG','COM','ALL'],default='ALL')
    p.add_argument('--geocode',help='Pour filtrer une commune ou un territoire')
    args=p.parse_args()
    if not args.input.is_file(): raise FileNotFoundError(args.input)
    levels=['DEP','REG'] if args.level=='ALL' else [args.level]
    if args.level=='COM' and not args.geocode:
        raise ValueError('Pour COM, préciser --geocode pour éviter un énorme Excel. Le CSV complet reste disponible.')
    summaries, detail=load(args.input,levels,args.geocode)
    if not summaries: raise ValueError('Aucune ligne trouvée pour ces filtres')
    wb=Workbook(); intro=wb.active;intro.title='LIRE_AVANT';intro.sheet_properties.tabColor='183A5B'
    intro.append(['CalcCAFÉ — Tableau lisible 2022–2025'])
    intro.append(['Périmètre', ', '.join(levels)])
    intro.append(['Source',str(args.input)])
    intro.append(['Synthèse','Une seule ligne par territoire et année. Les indicateurs démographiques sont des sommes par âge/sexe.'])
    intro.append(['Détail','Une ligne par âge et sexe ; les nuitées ne sont pas répétées.'])
    intro.append(['Étudiants','Répartition âge/sexe : estimation non validée. Les établissements sont au lieu d’études.'])
    intro.append(['Retraités','Approximation = résidents seniors ; estimation non validée.'])
    intro.append(['Tourisme','Nuitées camping de haute saison ; ne pas assimiler le total mixte à une année complète.'])
    intro.append(['Valeurs vides','Donnée indisponible ou non applicable : ce n’est pas zéro.'])
    intro.column_dimensions['A'].width=22;intro.column_dimensions['B'].width=110
    intro['A1'].font=Font(bold=True,size=16,color='183A5B')
    intro.freeze_panes='A2'
    rows=summary_rows(summaries)
    for lev in levels:
        subset=[r for r in rows if r[1]==lev]
        d=[r for r in detail if r[1]==lev]
        create_sheet(wb,f'SYNTHESE_{lev}',SUMMARY_COLS,subset,'1B7C58')
        create_sheet(wb,f'DETAIL_{lev}',DETAIL_COLS,d,'2E6FA3')
        print(f'[OK] {lev}: {len(subset):,} lignes de synthèse, {len(d):,} lignes de détail')
    args.output.parent.mkdir(parents=True,exist_ok=True)
    wb.save(args.output)
    print(f'[OK] Excel de présentation : {args.output}')
    print('[NOTE] Le gros CSV du script 38 est conservé sans modification.')

if __name__=='__main__':
    main()
