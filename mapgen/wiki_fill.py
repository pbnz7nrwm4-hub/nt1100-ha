#!/usr/bin/env python3
"""Uzupelnia brakujace opisy Wikipedii w ciekawe.json (bez przebudowy kafli i grafu). Python 3.9+. Wznawialne.
  python3 wiki_fill.py [--ws ~/apex-map-mac/ws] [--pauza 1.0] [--partia 10] [--max-minut 120]
Uzywa funkcji z ws/bin/miejsca.py (pobierz_wiki, skroc), wiec format opisu i zdjecia jest taki sam jak w budowie.
Odpowiada na HTTP 429: czeka Retry-After (albo 30 s, 60 s, ... do 10 min) i probuje dalej, postep zapisuje po kazdej partii.
Wynik: WS/wikipedia-fill/ciekawe.filled.json + fill-report.json + cache.json. Nie zmienia pakietu ani offline-map/.
Potem: MAKE-RELEASE.py build ... --ciekawe WS/wikipedia-fill/ciekawe.filled.json"""
import argparse,importlib.util,json,os,sys,time,urllib.error,urllib.parse
a=argparse.ArgumentParser();a.add_argument('--ws',default='~/apex-map-mac/ws');a.add_argument('--pauza',type=float,default=1.0)
a.add_argument('--partia',type=int,default=10);a.add_argument('--max-minut',type=float,default=120);a.add_argument('--mock',action='store_true')
a=a.parse_args();ws=os.path.expanduser(a.ws);out=os.path.join(ws,'wikipedia-fill');os.makedirs(out,exist_ok=True)
sp=importlib.util.spec_from_file_location('miejsca',os.path.join(ws,'bin','miejsca.py'));mj=importlib.util.module_from_spec(sp);sp.loader.exec_module(mj)
src=os.path.join(ws,'offline-map','ciekawe.json');data=json.load(open(src))
cp=os.path.join(out,'cache.json')
try:cache=json.load(open(cp))
except Exception:cache={}
def tytul(w):
    p=urllib.parse.unquote(w.split('/wiki/',1)[1]) if '/wiki/' in w else ''
    return p.replace('_',' ').strip()
brak=[x for x in data if not x.get('t') and x.get('w') and tytul(x['w'])]
tyt=sorted({tytul(x['w']) for x in brak if tytul(x['w']) not in cache})
print('bez opisu: %d wpisow, do pobrania tytulow: %d (cache: %d)'%(len([x for x in data if not x.get('t')]),len(tyt),len(cache)),flush=True)
t0=time.time();bledy=0
def fetch(part):
    if a.mock:return {t:('Opis %s. Drugie zdanie.'%t,'https://x/%s.jpg'%t,100) for t in part}
    wait=30
    for _ in range(12):
        try:return mj.pobierz_wiki(part)
        except urllib.error.HTTPError as e:
            if e.code not in(429,503):raise
            ra=e.headers.get('Retry-After');w=int(ra) if ra and ra.isdigit() else wait
            print('  HTTP %d, czekam %d s'%(e.code,w),flush=True);time.sleep(w);wait=min(wait*2,600)
    raise RuntimeError('Wikipedia dalej odmawia (429); uruchom ponownie pozniej, postep jest zapisany')
try:
    for i in range(0,len(tyt),a.partia):
        if (time.time()-t0)/60>a.max_minut:print('limit czasu, kontynuacja przy nastepnym uruchomieniu');break
        part=tyt[i:i+a.partia]
        try:
            for t,(o,z,d) in fetch(part).items():cache[t]={'o':mj.skroc(o),'z':z,'d':int(d or 0)}
        except RuntimeError as e:print(e);break
        except Exception as e:bledy+=1;print('  blad partii %d: %s'%(i,e),flush=True)
        json.dump(cache,open(cp+'.tmp','w'),ensure_ascii=False);os.replace(cp+'.tmp',cp)
        if i//a.partia%20==0:print('  %d/%d'%(min(i+a.partia,len(tyt)),len(tyt)),flush=True)
        time.sleep(a.pauza)
finally:
    json.dump(cache,open(cp+'.tmp','w'),ensure_ascii=False);os.replace(cp+'.tmp',cp)
n=0
for x in data:
    if x.get('t') or not x.get('w'):continue
    c=cache.get(tytul(x['w']))
    if c and c.get('o'):
        x['t']=c['o'];n+=1
        if c.get('z') and not x.get('z'):x['z']=c['z']
json.dump(data,open(os.path.join(out,'ciekawe.filled.json'),'w'),ensure_ascii=False,separators=(',',':'))
rep={'wpisow':len(data),'bez_opisu_przed':len(brak)+len([x for x in data if not x.get('t') and not x.get('w')])+n-n if False else sum(1 for x in json.load(open(src)) if not x.get('t')),
     'uzupelniono':n,'bez_opisu_po':sum(1 for x in data if not x.get('t')),'tytulow_w_cache':len(cache),'czas_s':int(time.time()-t0)}
json.dump(rep,open(os.path.join(out,'fill-report.json'),'w'),indent=1);print(json.dumps(rep,indent=1))
