#!/usr/bin/env python3
"""Usuwa z ciekawe.json krzyze, kapliczki, figury i ruiny (poza zamkami/dworami/palacami) wg decyzji Adriana z 1.12.2026.
Uzycie: ciekawe_filtr.py ciekawe.json wykluczone.json  (nadpisuje ciekawe.json atomowo, lista usunietych do wykluczone.json)"""
import json,os,re,sys
p,out=sys.argv[1],sys.argv[2]
d=json.load(open(p,encoding='utf-8'))
assert isinstance(d,list),'ciekawe.json: oczekiwano listy'
KRZ=re.compile(r'^(krzy[zż]|kapliczk|figur|pomnik krzy|przydro[zż]n|kaplic)',re.I)
RUIN=re.compile(r'ruin',re.I)
OK_RUIN=re.compile(r'zam(ek|ku|k)|dw[oó]r|pa[lł]ac|fort|twierdz|strażnic|strazic|baszt|wie[zż]a',re.I)
keep=[];drop=[]
for r in d:
    n=r.get('n','') or ''
    if KRZ.search(n) and not re.search(r'wzg[oó]rze|g[oó]ra|krzy[zż]ne',n,re.I):drop.append(r)
    elif RUIN.search(n) and not OK_RUIN.search(n):drop.append(r)
    else:keep.append(r)
t=p+'.tmp';json.dump(keep,open(t,'w',encoding='utf-8'),ensure_ascii=False,separators=(',',':'));os.replace(t,p)
json.dump([{'n':r.get('n'),'g':r.get('g') or r.get('c')} for r in drop],open(out,'w',encoding='utf-8'),ensure_ascii=False,indent=1)
print('ciekawe: zostaje %d, usunieto %d (lista: %s)'%(len(keep),len(drop),out))
