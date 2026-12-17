#!/usr/bin/env python3
"""Naprawa listy POI (poi.json) wg polityki snapshotu: Overture tam, gdzie jest zrodlem; wykluczone (zamkniete, historyczne marki, OSM-duplikaty) wypadaja.
  python3 poi_z_snapshotu.py [--ws ~/apex-map-mac/ws] [--core KATALOG_CORE] [--out poi-extra.fixed.json]
Wejscie: poi-extra.json (z surowego OSM), poi-snapshot.json (records + excluded), core/g_*.ntg2 (obrys Polski = wezly grafu).
Wynik: poi-extra.fixed.json + poi-extra.fixed.report.json. Nic nie nadpisuje. Tylko biblioteka standardowa."""
import argparse,glob,json,os,struct,collections
H=struct.Struct('<4sBBHhhIIIII');N=struct.Struct('<QiiII')
def L(p):
    d=json.load(open(p));return d if isinstance(d,list) else next(v for v in d.values() if isinstance(v,list))
def poland_cells(core):
    cells=set()
    for p in sorted(glob.glob(os.path.join(core,'g_*.ntg2'))):
        b=open(p,'rb').read();h=H.unpack_from(b);nn=h[6]
        for nid,la,lo,f,d in N.iter_unpack(b[H.size:H.size+N.size*nn]):cells.add((int(la/1e6*250),int(lo/1e6*250)))
    return cells
def in_pl(cells,la,lo):
    a,b=int(la*250),int(lo*250)
    return any((a+i,b+j) in cells for i in(-1,0,1) for j in(-1,0,1))
def key(la,lo,k):return (round(la*1e5),round(lo*1e5),k)
def row(r):
    la,lo=r['lat'],r['lon'];k=r['category_id'];x=dict(latE6=int(round(la*1e6)),lonE6=int(round(lo*1e6)))
    a=(r.get('address') or '').strip();c=(r.get('city') or '').strip()
    if a or c:x['addr']=(a+', '+c).strip(', ')
    if r.get('subtype'):x['sub']=r['subtype']
    if r.get('brand'):x['brand']=r['brand']
    if k in(16,19,20,21,22,23,24,25) and r.get('fee') in('yes','no','free','paid'):x['fee']={'free':'no','paid':'yes'}.get(r['fee'],r['fee'])
    if r.get('name') and k!=10:x['name']=r['name']
    x['k']=k;return x
def main():
    a=argparse.ArgumentParser();a.add_argument('--ws',default='~/apex-map-mac/ws');a.add_argument('--core');a.add_argument('--out');a=a.parse_args()
    W=os.path.expanduser(a.ws);core=a.core or os.path.join(W,'offline-map/core');out=a.out or os.path.join(W,'poi-extra.fixed.json')
    S=json.load(open(os.path.join(W,'poi-snapshot.json')));P=L(os.path.join(W,'poi-extra.json'))
    ex=collections.defaultdict(set)
    for e in S['excluded']:ex[e.get('reason')].add(key(e['lat'],e['lon'],e.get('category_id')))
    allex=set().union(*ex.values()) if ex else set()
    cells=poland_cells(core);rep=collections.Counter();keep=[];have=set();near=collections.defaultdict(list)
    def addn(la,lo,k,ref=None):near[(k,int(la*2000),int(lo*2000))].append((la,lo,ref))
    def has_near(la,lo,k,m):
        a,b=int(la*2000),int(lo*2000)
        for i in(-1,0,1):
            for j in(-1,0,1):
                for (x,y,ref) in near.get((k,a+i,b+j),()):
                    if ((x-la)*111320)**2+((y-lo)*111320*0.64)**2<m*m:return ref if ref is not None else True
        return False
    okp=set();okg=collections.defaultdict(list)
    def okn(la,lo,m=12):
        a,b=int(la*2000),int(lo*2000)
        for i in(-1,0,1):
            for j in(-1,0,1):
                for x,y in okg.get((a+i,b+j),()):
                    if ((x-la)*111320)**2+((y-lo)*111320*0.64)**2<m*m:return True
        return False
    for r in S['records']:
        if r.get('category_id')==19 and r.get('access')=='public' and (r.get('name') or r.get('fee') in('free','paid','yes','no')):okp.add(key(r['lat'],r['lon'],19));okg[(int(r['lat']*2000),int(r['lon']*2000))].append((r['lat'],r['lon']))
    for r in P:
        kk=key(r['latE6']/1e6,r['lonE6']/1e6,r.get('k'))
        if kk in allex:rep['usuniete_wykluczone']+=1;continue
        if r.get('k')==19:
            if kk not in okp and not okn(r['latE6']/1e6,r['lonE6']/1e6):rep['parkingi_odrzucone_nie_publiczne_lub_bez_danych']+=1;continue
            rep['parkingi_zostaly']+=1
        keep.append(r);have.add(kk);addn(r['latE6']/1e6,r['lonE6']/1e6,r.get('k'),r)
    for r in S['records']:
        k=r.get('category_id')
        if k is None or not(10<=k<=19):continue
        if not any(str(x).startswith('overture:') for x in r.get('keys',[])):continue
        if r.get('status') in('closed','permanently_closed'):rep['pominiete_zamkniete']+=1;continue
        if not in_pl(cells,r['lat'],r['lon']):rep['poza_polska']+=1;continue
        kk=key(r['lat'],r['lon'],k)
        dup=has_near(r['lat'],r['lon'],k,60 if k==10 else 35) or (True if kk in have else False)
        if dup:
            rep['pominiete_duplikaty_k%d'%k]+=1
            if k==10 and isinstance(dup,dict) and r.get('brand') and r['brand']!='Bliska' and dup.get('brand')!=r['brand']:dup['brand']=r['brand'];rep['marka_stacji_z_overture']+=1
            continue
        keep.append(row(r));have.add(kk);addn(r['lat'],r['lon'],k,keep[-1]);rep['dodane_z_overture_k%d'%k]+=1
    PR={10:0,11:1,12:1,14:1,13:1,19:2,18:2}
    maks=300000;maksb=24e6;ucieto=0;out_rows=[];b=2
    for r in sorted(keep,key=lambda r:(PR.get(r.get('k'),3),0 if r.get('addr') else 1,r['latE6'],r['lonE6'])):
        n=len(json.dumps(r,ensure_ascii=False,separators=(',',':')).encode())+1
        if len(out_rows)>=maks or b+n>maksb:ucieto+=1;continue
        out_rows.append(r);b+=n
    rep['ucieto_limitem']=ucieto;keep=sorted(out_rows,key=lambda r:(r['latE6'],r['lonE6']))
    json.dump(keep,open(out,'w'),ensure_ascii=False,separators=(',',':'))
    rep['bylo']=len(P);rep['jest']=len(keep);rep['MB']=round(os.path.getsize(out)/1e6,1)
    json.dump(dict(rep),open(out.replace('.json','.report.json'),'w'),indent=1,ensure_ascii=False)
    print(json.dumps(dict(rep),indent=1,ensure_ascii=False))
main()
