#!/usr/bin/env python3
"""mapgen: jeden skrypt "cala mapa na Macu" (Python 3.9+, tylko biblioteka standardowa + openssl).
Podkomendy:
  run [--rebuild KROK ...] [--no-sign]   wszystkie etapy, wznawialnie; status.json w formacie agenta Stacji 1.6.0
  status                                  wypisuje biezacy status (JSON)
  publish-check [--tryb integracja|publikacja]   exit 0 tylko gdy bramki i podpis pozwalaja (egzekwowanie bramki)
  attest ID STAN [--note TEKST]           reczne potwierdzenie bramki (konsument/odbior/binaria), np. po odczycie na T797
Konfiguracja: ~/apex-map-mac/mapgen/params.json (domyslne w DEFAULTS). Nic nie publikuje, nie rusza CT100 ani Stacji.
Haslo klucza wydawcy wpisuje sie tylko w pytaniu openssl; mapgen go nie czyta ani nie zapisuje."""
import argparse,datetime,hashlib,json,os,shutil,subprocess,sys,threading,time,zipfile
H=os.path.expanduser('~');M=os.path.join(H,'apex-map-mac');D=os.path.join(M,'mapgen')
DEFAULTS={
 'ws':M+'/ws','pbf':M+'/poland.osm.pbf','ir_dir':H+'/apex-ir-mac/ir','emit_dir':H+'/apex-ir-mac/seed-emit/graph-emission',
 'operator':H+'/apex-ir-mac/op-r42','release_out':M+'/release','key':H+'/.apex-map-key/wydawca.pem',
 'approval_id':None,'integration_only':True,
 'scripts':{'ir':D+'/scripts/MAC-IR.sh','emit':D+'/scripts/MAC-EMIT.sh','map':D+'/scripts/MAC-MAP.sh',
            'validate':D+'/VALIDATE-PACKAGE-RC.py','release':D+'/MAKE-RELEASE.py'},
 'extra_dir':H+'/apex-105-out/pliki-dodatkowe','style_script':D+'/style/STYLE-1.0.5.py','poi_fix':D+'/poi/poi_z_snapshotu.py','fresh_script':D+'/scripts/FRESH-WS.sh',
 'lab_zip':'APEX-MAP-POLAND-GRAPH2-LAB-NOT_FOR_NAVIGATION.zip','format_grafu':'apex-map-d1-graph/2.0'}
STEPS=[('przygotowanie',120),('dane',3500),('core',2200),('kafle',4700),('kontrola',600)]
STATUS=os.path.join(M,'agent-status.json');ATT=os.path.join(D,'attest.json');STATE=os.path.join(D,'state.json')
def now():return datetime.datetime.now(datetime.timezone.utc)
def jl(p,d=None):
    try:return json.load(open(p))
    except Exception:return d
def jw(p,o):
    os.makedirs(os.path.dirname(p),exist_ok=True);t=p+'.tmp';json.dump(o,open(t,'w'),ensure_ascii=False,indent=1);os.replace(t,p)
def params():
    p=json.loads(json.dumps(DEFAULTS));u=jl(os.path.join(D,'params.json'),{})
    for k,v in u.items():
        if isinstance(v,dict) and isinstance(p.get(k),dict):p[k].update(v)
        else:p[k]=v
    for k in('ws','pbf','ir_dir','emit_dir','operator','release_out','key','extra_dir','style_script','poi_fix','fresh_script'):p[k]=os.path.expanduser(p[k])
    return p
def sha_file(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for b in iter(lambda:f.read(1<<22),b''):h.update(b)
    return h.hexdigest()
def files_hash(items):
    h=hashlib.sha256()
    for p,sz,sh in sorted(items,key=lambda x:x[0].encode('utf-8')):h.update(('%s\t%d\t%s\n'%(p,sz,sh)).encode('utf-8'))
    return h.hexdigest()
# ---------- bramki i zrodla (tylko to, co sprawdzone) ----------
def build_gates(P,val,rel):
    att=jl(ATT,{});G=[]
    def g(id_,stan,przyczyna,raport=None):G.append({'id':id_,'stan':stan,'przyczyna':przyczyna,'raport':raport})
    ck=(val or {}).get('checks',{})
    def c(n):return (ck.get(n) or {}).get('status')
    if not val:
        for i in('generator','dataset','poi'):g(i,'nie_wykonano','walidacja jeszcze nie byla uruchomiona')
    else:
        gen=[c('gate_pass_zero_blockers'),c('graph_generation_id_recomputed'),c('SHA256SUMS_vs_members')]
        g('generator','ok' if all(x=='PASS' for x in gen) else 'blad','bramka kraju PASS, 0 blokad, graph_generation_id i sumy zgodne' if all(x=='PASS' for x in gen) else 'niezaliczone: '+', '.join(n for n,x in zip(('gate','gid','sumy'),gen) if x!='PASS'),'VALIDATION.json')
        fails=[n for n,v in ck.items() if v.get('status')!='PASS']
        g('dataset','ok' if not fails else 'blad','wszystkie kontrole techniczne PASS (%d)'%len(ck) if not fails else 'FAIL: '+', '.join(fails[:4]),'VALIDATION.json')
        g('poi','ok' if c('poi_and_places_nonempty')=='PASS' else 'blad',(ck.get('poi_and_places_nonempty') or {}).get('detail','brak kontroli'),'VALIDATION.json')
    for i,opis in(('binaria','biblioteki natywne w APK: kontrola po stronie watku Apex'),('konsument','odczyt natywny paczki na T797'),('odbior','odbior Adriana po jezdzie/odczycie')):
        a=att.get(i)
        g(i,a['stan'] if a else 'nie_wykonano',(a.get('note') or opis) if a else opis,a.get('raport') if a else None)
    return G
def build_sources(P):
    Z=[];bi=jl(os.path.join(P['ws'],'build-inputs.json'),{}) or {};ps=jl(os.path.join(P['ws'],'poi-snapshot.json'),{}) or {}
    pbf_ok=None
    try:
        pb=bi['poland'];pbf_ok=os.path.getsize(P['pbf'])==pb['bytes'] and sha_file(P['pbf'])==pb['sha256']
    except Exception:pass
    def z(n,rola,wer,stan,spr=None):Z.append({'nazwa':n,'rola':rola,'wersja':wer,'stan':stan,'sprawdzono':spr or now().strftime('%Y-%m-%d %H:%M')})
    z('OSM (PBF)','graf, kartografia, infrastruktura',(bi.get('poland') or {}).get('sha256','')[:12] or None,'ok' if pbf_ok else ('blad' if pbf_ok is False else 'nieznane'))
    ov=ps.get('release') or ps.get('overture_release') or ps.get('version')
    z('Overture Places','miejsca komercyjne (POI)',ov,'ok' if ov else 'nieznane')
    return Z
# ---------- status ----------
class St:
    def __init__(s,P):s.P=P;s.t0=time.time();s.cur=None;s.cur0=0;s.done={};s.err=None;s.note=None;s.status='buduje';s.val=None;s.rel=None;s.gate=None
    def doc(s):
        tot=sum(e for _,e in STEPS);dn=sum(e for k,e in STEPS if k in s.done)
        el=(time.time()-s.cur0) if s.cur else 0;exp=dict(STEPS).get(s.cur,0);cur=min(el,exp*0.95)
        pct=int(100*(dn+cur)/tot) if s.status in('buduje',) else (100 if s.status=='gotowa_do_publikacji' else int(100*dn/tot))
        rest=max(0,tot-dn-cur);end=(datetime.datetime.now()+datetime.timedelta(seconds=rest)).strftime('%H:%M')
        kroki=[{'krok':k,'stan':'zrobiony' if k in s.done else ('trwa' if k==s.cur else 'oczekuje'),'s':int(el) if k==s.cur else s.done.get(k,0),'oczekiwane_s':e} for k,e in STEPS]
        r=s.rel or {}
        d={'status':s.status,'region':'polska','aktualizacja':now().strftime('%Y-%m-%dT%H:%M:%SZ'),'miernik':'etapy x oczekiwany czas (Mac M1 Max); to szacunek',
           'postep':{'procent':pct,'nr_kroku':(([k for k,_ in STEPS].index(s.cur)+1) if s.cur else len(STEPS)),'kroków':len(STEPS),'pozostalo_s':int(rest),'koniec':end,'kroki':kroki},
           'paczka':{'sha256':r.get('archive_sha256'),'format_grafu':s.P['format_grafu'] if r else None,'graph_generation_id':r.get('graph_generation_id'),
                     'files_sha256':r.get('files_sha256'),'release_approval_id':r.get('release_approval_id'),'integration_only':r.get('integration_only'),'podpisana':bool(r.get('signature_verified'))},
           'zrodla':build_sources(s.P),'bramki':build_gates(s.P,s.val,s.rel)}
        if s.gate:d['bramka_publikacji']=s.gate
        if s.err:d['blad']=s.err
        if s.note:d['decyzja']=s.note
        return d
    def write(s):jw(STATUS,s.doc())
def sh(cmd,log,env=None):
    with open(log,'ab') as f:
        f.write(('\n=== %s %s\n'%(now().isoformat(),' '.join(cmd))).encode());f.flush()
        return subprocess.call(cmd,stdout=f,stderr=subprocess.STDOUT,env=env)
def run(a):
    if getattr(a,'fresh',False):
        P0=params()
        if subprocess.call(['bash',P0['fresh_script']]):sys.exit('FRESH-WS.sh nie powiodl sie: nowego katalogu roboczego nie utworzono (stary bez zmian)')
        st0=jl(STATE,{})
        for k in('kafle','kontrola'):st0.pop(k,None)
        jw(STATE,st0)
    P=params();os.environ['MAPGEN_WS']=P['ws'];os.makedirs(D,exist_ok=True);log=os.path.join(D,'mapgen.log');S=St(P);S.write()
    stop=threading.Event()
    def tick():
        while not stop.wait(30):S.write()
    threading.Thread(target=tick,daemon=True).start()
    st=jl(STATE,{});done_=lambda k:k not in(a.rebuild or []) and st.get(k)
    def begin(k):S.cur=k;S.cur0=time.time();S.write();print(now().strftime('%H:%M:%S'),'START',k,flush=True)
    def end(k,ok=True):
        if ok:S.done[k]=int(time.time()-S.cur0);st[k]=True;jw(STATE,st)
        S.cur=None;S.write()
    def fail(k,msg):S.status='blad';S.err='[%s] %s'%(k,msg);S.cur=None;S.write();stop.set();print('STOP',S.err);sys.exit(2)
    sc=P['scripts']
    begin('przygotowanie')
    for n,p in(('pbf',P['pbf']),('operator',P['operator']),('ws',P['ws'])):
        if not os.path.exists(p):fail('przygotowanie','brak %s: %s'%(n,p))
    for n in('ir','emit','map','validate','release'):
        if not os.path.exists(os.path.expanduser(sc[n])):fail('przygotowanie','brak skryptu %s: %s'%(n,sc[n]))
    if not P['approval_id']:fail('przygotowanie','brak approval_id w params.json (zgoda Adriana, np. ADRIAN-20261215-...-01)')
    if subprocess.call('cd "%s" && shasum -a 256 -c SHA256SUMS | grep -v ": OK$"'%P['operator'],shell=True,stdout=subprocess.DEVNULL)==0:fail('przygotowanie','operator niezgodny z SHA256SUMS')
    end('przygotowanie')
    for k,key,outf,script in(('dane','ir',os.path.join(P['ir_dir'],'ir-manifest.json'),sc['ir']),('core','emit',os.path.join(P['emit_dir'],'emission.json'),sc['emit'])):
        begin(k)
        if done_(k) and os.path.exists(outf):print('  pominiete (wynik jest):',outf)
        elif os.path.exists(outf) and k not in(a.rebuild or []):print('  pominiete (wynik jest):',outf)
        else:
            if sh(['bash',os.path.expanduser(script)],log):fail(k,'skrypt %s zwrocil blad, log: %s'%(key,log))
        end(k)
    begin('kafle')
    labzip=os.path.join(P['ws'],P['lab_zip'])
    if os.path.exists(labzip) and 'kafle' not in(a.rebuild or []):print('  pominiete (paczka LAB jest)')
    elif sh(['bash',os.path.expanduser(sc['map'])],log):fail('kafle','MAC-MAP.sh blad, log: %s'%log)
    end('kafle')
    begin('kontrola');S.status='buduje'
    if sh([sys.executable,os.path.expanduser(sc['validate']),labzip,P['operator']],log):
        S.val=jl(os.path.join(P['ws'],'VALIDATION.json'));fail('kontrola','walidacja techniczna nie przeszla (VALIDATION.json)')
    S.val=jl(os.path.join(P['ws'],'VALIDATION.json'))
    ro=P['release_out'];rep=os.path.join(ro,'release-report.json')
    if a.no_sign or not sys.stdin.isatty():
        S.status='bezczynny';S.note='walidacja PASS; czeka na podpis (uruchom ponownie z terminala: haslo klucza wydawcy)';end('kontrola',False);stop.set();print(S.note);return
    cmd=[sys.executable,os.path.expanduser(sc['release']),'build',labzip,ro,'--approval-id',P['approval_id'],'--key',P['key']]
    fc=os.path.join(P['ws'],'wikipedia-fill','ciekawe.filled.json')
    if os.path.exists(fc):cmd+=['--ciekawe',ciekawe_przefiltruj(P,fc)]
    if not P['integration_only']:cmd.append('--publication')
    if subprocess.call(cmd):fail('kontrola','budowa/podpis paczki nie powiodly sie')
    S.rel=jl(rep);S.write();S.gate=pub_check(P,'integracja' if P['integration_only'] else 'publikacja',S)
    S.status='gotowa_do_publikacji' if S.gate['dozwolone'] else 'bezczynny'
    if not S.gate['dozwolone']:S.note='paczka podpisana, ale bramka nie pozwala: '+'; '.join(S.gate['powody'])
    end('kontrola');stop.set();print(json.dumps(S.doc()['paczka'],indent=1))
def ciekawe_przefiltruj(P,fc):
    """Wypelnione opisy (wikipedia-fill) pochodza ze starej listy: te same reguly co ciekawe_filtr.py (bez krzyzy/kapliczek/figur/ruin innych niz zamki)."""
    out=os.path.join(P['ws'],'ciekawe.filled.filtered.json');shutil.copyfile(fc,out)
    if subprocess.call([sys.executable,os.path.join(D,'ciekawe_filtr.py'),out,os.path.join(P['ws'],'evidence','ciekawe-filled-wykluczone.json')]):sys.exit('ciekawe_filtr nie powiodl sie')
    return out
def sign(a):
    """Podpis juz zbudowanej i zwalidowanej paczki LAB (bez ponownej budowy). Haslo: --passin-stdin (pierwsza linia stdin) albo pytanie openssl w terminalu."""
    P=params();labzip=os.path.join(P['ws'],P['lab_zip']);ro=P['release_out']
    if not os.path.exists(labzip):sys.exit('brak paczki LAB: '+labzip)
    if not P['approval_id']:sys.exit('brak approval_id w params.json')
    S=St(P);S.val=jl(os.path.join(P['ws'],'VALIDATION.json'));S.done={k:0 for k,_ in STEPS[:-1]}
    cmd=[sys.executable,os.path.expanduser(P['scripts']['release']),'build',labzip,ro,'--approval-id',P['approval_id'],'--key',P['key']]
    fc=a.ciekawe or os.path.join(P['ws'],'wikipedia-fill','ciekawe.filled.json')
    if os.path.exists(fc):cmd+=['--ciekawe',ciekawe_przefiltruj(P,fc)]
    if not P['integration_only']:cmd.append('--publication')
    style_dir=a.style_dir
    if not style_dir and os.path.isfile(P['style_script']):
        style_dir=os.path.join(P['ws'],'style-out');shutil.rmtree(style_dir,ignore_errors=True)
        if subprocess.call([sys.executable,P['style_script'],os.path.join(P['ws'],'offline-map'),style_dir]):sys.exit('STYLE nie powiodl sie')
    if style_dir:cmd+=['--style-dir',style_dir]
    extra=a.extra_dir or (P['extra_dir'] if os.path.isdir(P['extra_dir']) else None)
    if extra:cmd+=['--extra-dir',extra]
    poi=a.poi
    if not poi and os.path.isfile(P['poi_fix']):
        poi=os.path.join(P['ws'],'poi-extra.fixed.json')
        if subprocess.call([sys.executable,P['poi_fix'],'--ws',P['ws'],'--core',os.path.join(P['ws'],'offline-map','core'),'--out',poi]):sys.exit('poi_z_snapshotu nie powiodl sie')
    if poi:cmd+=['--poi',poi]
    try:
        _src=json.load(open(os.path.join(P['ws'],'poi-snapshot.json'))).get('sources',{})
        _o=(_src.get('osm',{}).get('release') or '');_o=_o.split('-',1)[1][:10] if _o.startswith('geofabrik-') else _o[:10]
        if _o:cmd+=['--osm-date',_o]
        if _src.get('overture',{}).get('release'):cmd+=['--overture-release',_src['overture']['release']]
    except Exception as ex:print('daty zrodel: brak (%s)'%ex)
    if a.passin_stdin:cmd.append('--passin-stdin')
    if subprocess.call(cmd):
        S.status='blad';S.err='[kontrola] podpis/budowa paczki nie powiodly sie';S.write();sys.exit(2)
    S.rel=jl(os.path.join(ro,'release-report.json'));S.gate=pub_check(P,'integracja' if P['integration_only'] else 'publikacja')
    S.status='gotowa_do_publikacji' if S.gate['dozwolone'] else 'bezczynny'
    if not S.gate['dozwolone']:S.note='paczka podpisana, ale bramka nie pozwala: '+'; '.join(S.gate['powody'])
    S.done['kontrola']=0;S.write();print(json.dumps(S.doc()['paczka'],indent=1))
# ---------- egzekwowanie bramki ----------
def verify_package(P,rel):
    z=os.path.join(P['release_out'],rel['archive']);zf=zipfile.ZipFile(z);items=[]
    for i in zf.infolist():
        if i.filename in('release.json','release.sig'):continue
        h=hashlib.sha256()
        with zf.open(i) as f:
            for b in iter(lambda:f.read(1<<22),b''):h.update(b)
        items.append((i.filename,i.file_size,h.hexdigest()))
    rj=json.loads(zf.read('release.json'))
    if files_hash(items)!=rj['files_sha256']:return 'files_sha256 w paczce niezgodny'
    if sha_file(z)!=rel['archive_sha256']:return 'archive_sha256 niezgodny z raportem'
    pub=P['key'][:-4]+'.pub.pem';tmp=os.path.join(D,'.v');os.makedirs(D,exist_ok=True)
    open(tmp+'.json','wb').write(zf.read('release.json'));open(tmp+'.sig','wb').write(zf.read('release.sig'))
    r=subprocess.run(['openssl','dgst','-sha256','-verify',pub,'-signature',tmp+'.sig',tmp+'.json'],capture_output=True)
    for e in('.json','.sig'):os.remove(tmp+e)
    return None if r.returncode==0 else 'podpis niepoprawny'
def pub_check(P,tryb,S=None):
    why=[];rel=jl(os.path.join(P['release_out'],'release-report.json'))
    val=jl(os.path.join(P['ws'],'VALIDATION.json'))
    if not rel:why.append('brak release-report.json (paczka nie jest podpisana)')
    else:
        e=verify_package(P,rel)
        if e:why.append(e)
        if tryb=='publikacja' and rel.get('integration_only'):why.append('paczka ma integration_only=true (zgoda tylko na integracje)')
    need=('generator','dataset','poi') if tryb=='integracja' else ('generator','dataset','poi','binaria','konsument','odbior')
    gm={g['id']:g for g in build_gates(P,val,rel)}
    for i in need:
        if gm[i]['stan']!='ok':why.append('bramka %s: %s (%s)'%(i,gm[i]['stan'],gm[i]['przyczyna']))
    return {'tryb':tryb,'dozwolone':not why,'powody':why,'sprawdzono':now().strftime('%Y-%m-%dT%H:%M:%SZ')}
def main():
    p=argparse.ArgumentParser();s=p.add_subparsers(dest='c',required=True)
    r=s.add_parser('run');r.add_argument('--rebuild',nargs='*');r.add_argument('--no-sign',action='store_true');r.add_argument('--fresh',action='store_true')
    sg=s.add_parser('sign');sg.add_argument('--passin-stdin',action='store_true');sg.add_argument('--ciekawe');sg.add_argument('--style-dir');sg.add_argument('--extra-dir');sg.add_argument('--poi')
    s.add_parser('status');q=s.add_parser('publish-check');q.add_argument('--tryb',default='integracja',choices=['integracja','publikacja'])
    t=s.add_parser('attest');t.add_argument('id',choices=['binaria','konsument','odbior']);t.add_argument('stan',choices=['ok','blad','nie_wykonano']);t.add_argument('--note');t.add_argument('--raport')
    a=p.parse_args()
    if a.c=='run':run(a)
    elif a.c=='sign':sign(a)
    elif a.c=='status':print(open(STATUS).read() if os.path.exists(STATUS) else '{}')
    elif a.c=='publish-check':
        g=pub_check(params(),a.tryb);print(json.dumps(g,ensure_ascii=False,indent=1));sys.exit(0 if g['dozwolone'] else 3)
    else:
        att=jl(ATT,{});att[a.id]={'stan':a.stan,'note':a.note,'raport':a.raport,'czas':now().strftime('%Y-%m-%dT%H:%M:%SZ')};jw(ATT,att);print('zapisano',a.id,a.stan)
main()
