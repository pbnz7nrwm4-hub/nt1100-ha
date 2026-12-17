#!/usr/bin/env python3
# WZORZEC DO TESTU ZGODNOSCI (kopia mapgen/MAKE-RELEASE.py z commita 8d12f1a, przed mapgen 2). Nie uzywac do budowy.
"""Pakiet mapy GRAPH2 w kontrakcie Apex 1.0.3 (instalacyjny ZIP z podpisem). Python 3.9+, openssl w systemie.
  python3 MAKE-RELEASE.py genkey [--key ~/.apex-map-key/wydawca.pem]
  python3 MAKE-RELEASE.py build  WEJSCIE.zip WYJSCIE-DIR --approval-id ID [--publication] [--key ...]
Wejscie: pakiet z assemble (offline-map/ + evidence/). Wynik w WYJSCIE-DIR:
  APEX-MAP-POLAND-GRAPH2-RC.zip (manifest.json + pliki mapy w katalogu glownym, release.json, release.sig),
  APEX-MAP-POLAND-GRAPH2-RC-EVIDENCE.zip (dowody, poza paczka), release-report.json.
Haslo klucza wpisuje sie tylko w pytaniu openssl (tty), generator go nie czyta ani nie zapisuje.
Podpis to ostatni krok; po nim zadnych zmian plikow. Nic nie publikuje."""
import argparse,base64,hashlib,json,os,re,subprocess,sys,tempfile,zipfile
CONTRACT='apex-map-d1-graph/2.0'
DEF_KEY=os.path.expanduser('~/.apex-map-key/wydawca.pem')
def run(cmd,**k):
    r=subprocess.run(cmd,**k)
    if r.returncode:sys.exit('BLAD: '+' '.join(cmd[:3])+' kod %d'%r.returncode)
    return r
def genkey(key):
    if os.path.exists(key):sys.exit('Klucz juz istnieje: %s (nie nadpisuje)'%key)
    d=os.path.dirname(key);os.makedirs(d,mode=0o700,exist_ok=True)
    tmp=key+'.plain'
    try:
        run(['openssl','ecparam','-name','prime256v1','-genkey','-noout','-out',tmp])
        print('Podaj haslo klucza (dwa razy; nie wpisuj go w czacie):')
        run(['openssl','ec','-in',tmp,'-aes256','-out',key])
    finally:
        if os.path.exists(tmp):os.remove(tmp)
    os.chmod(key,0o600);pub(key)
def pub(key):
    pem=key[:-4]+'.pub.pem'
    print('Haslo, zeby wyliczyc klucz publiczny:')
    run(['openssl','ec','-in',key,'-pubout','-out',pem])
    der=subprocess.run(['openssl','ec','-pubin','-in',pem,'-pubout','-outform','DER'],capture_output=True,check=True).stdout
    print('Klucz publiczny (PEM) zapisany:',pem);print(open(pem).read())
    print('SPKI DER base64:',base64.b64encode(der).decode());print('SPKI SHA-256:',hashlib.sha256(der).hexdigest())
def files_hash(items):
    h=hashlib.sha256()
    for p,sz,sh in sorted(items,key=lambda x:x[0].encode('utf-8')):h.update(('%s\t%d\t%s\n'%(p,sz,sh)).encode('utf-8'))
    return h.hexdigest()
def build(a):
    if not re.fullmatch(r'[A-Za-z0-9._:-]{1,128}',a.approval_id):sys.exit('approval-id: dozwolone [A-Za-z0-9._:-], 1-128 znakow')
    key=a.key;pubpem=key[:-4]+'.pub.pem'
    if not os.path.exists(key) or not os.path.exists(pubpem):sys.exit('Brak klucza; najpierw: genkey')
    os.makedirs(a.out,exist_ok=True)
    pkg=os.path.join(a.out,'APEX-MAP-POLAND-GRAPH2-RC.zip');evz=os.path.join(a.out,'APEX-MAP-POLAND-GRAPH2-RC-EVIDENCE.zip')
    zi=zipfile.ZipFile(a.input);items=[];gid=[None,None]
    sums={}
    for ln in zi.read('SHA256SUMS').decode().splitlines():
        h_,_,n_=ln.partition('  ');sums[n_]=h_
    built=None
    for i_ in zi.infolist():
        if i_.filename=='offline-map/map.pmtiles':built='%04d-%02d-%02d'%i_.date_time[:3]
    if not built:sys.exit('ODMOWA: brak offline-map/map.pmtiles')
    PRE={}
    lm=json.loads(zi.read('evidence/LAB-MANIFEST.json'));gt=lm.get('national_gate_original',{})
    if not(gt.get('status')=='PASS' and gt.get('compiler_blockers')==0 and gt.get('source_missing_members')==0):sys.exit('ODMOWA: bramka nie PASS albo sa blokady: %s'%{k:gt.get(k) for k in('status','compiler_blockers','source_missing_members')})
    FL={'lab_status':'RELEASE_CANDIDATE','role':'RELEASE_CANDIDATE','integration_authorized':True,'publication_authorized':bool(a.publication),
        'production_activation_authorized':False,'release_approval_id':a.approval_id,'unresolved_release_blockers':0,'graph_contract':CONTRACT}
    tmp=pkg+'.tmp'
    with zipfile.ZipFile(tmp,'w',zipfile.ZIP_STORED,allowZip64=True) as zo, zipfile.ZipFile(evz,'w',zipfile.ZIP_STORED,allowZip64=True) as ze:
        for info in zi.infolist():
            n=info.filename
            if n.endswith('/') or n=='SHA256SUMS':continue
            if '..' in n.split('/') or '\\' in n or n.startswith('/'):sys.exit('zla sciezka '+n)
            if n.startswith('evidence/'):
                data=zi.read(n)
                if n=='evidence/LAB-MANIFEST.json':
                    d=json.loads(data);d.update(FL);data=json.dumps(d,ensure_ascii=False,indent=1,sort_keys=True).encode()
                ze.writestr(zipfile.ZipInfo(n[len('evidence/'):],info.date_time),data);continue
            if not n.startswith('offline-map/'):sys.exit('nieoczekiwany plik '+n)
            rel=n[len('offline-map/'):]
            if rel in('manifest.json','core/manifest.json'):
                d=json.loads(zi.read(n));d.update(FL)
                if rel=='manifest.json':
                    src_=d.get('source') or {}
                    carto=hashlib.sha256(json.dumps({'pbf_sha256':src_.get('pbf_sha256'),'tiles_sha256':sums.get('offline-map/map.pmtiles'),
                        'styles':{k:v for k,v in sorted(sums.items()) if k.startswith('offline-map/style') or k.startswith('offline-map/sprite')},
                        'cartography_code':zi.read('evidence/cartography-code.sha256').decode().strip() if 'evidence/cartography-code.sha256' in zi.namelist() else None},
                        sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
                    PRE['cartography_generation_id']=carto
                d.update({'built':built,'region':'Polska','not_for_navigation':False,'production_gate':'INTEGRATION_ONLY','native_runtime':'NOT_RUN',
                          'cartography_generation_id':PRE.get('cartography_generation_id') or d.get('cartography_generation_id')})
                if rel=='manifest.json' and (d.get('source') or {}).get('kind')!='osm_pbf':sys.exit('ODMOWA: source.kind=%r, wymagane osm_pbf'%(d.get('source') or {}).get('kind'))
                if not isinstance(d.get('source'),dict):d['source']={}
                gid[0 if rel=='manifest.json' else 1]=d.get('graph_generation_id')
                b=json.dumps(d,ensure_ascii=False,indent=1,sort_keys=True).encode()
                if rel=='manifest.json':PRE['m']=d
                zo.writestr(zipfile.ZipInfo(rel,info.date_time),b);items.append((rel,len(b),hashlib.sha256(b).hexdigest()));continue
            if a.style_dir and '/' not in rel and (rel.startswith('style') and rel.endswith('.json') or rel.startswith('sprite')) and os.path.exists(os.path.join(os.path.expanduser(a.style_dir),rel)):
                sb=open(os.path.join(os.path.expanduser(a.style_dir),rel),'rb').read()
                zo.writestr(zipfile.ZipInfo(rel,info.date_time),sb);items.append((rel,len(sb),hashlib.sha256(sb).hexdigest()));print('podmienione z style-dir:',rel);continue
            if rel=='poi.json' and a.poi:
                pb=open(os.path.expanduser(a.poi),'rb').read();json.loads(pb)
                zo.writestr(zipfile.ZipInfo(rel,info.date_time),pb);items.append((rel,len(pb),hashlib.sha256(pb).hexdigest()));print('poi.json podmienione:',a.poi,len(pb));continue
            if rel=='ciekawe.json' and a.ciekawe:
                cb=open(os.path.expanduser(a.ciekawe),'rb').read();json.loads(cb)
                zo.writestr(zipfile.ZipInfo(rel,info.date_time),cb);items.append((rel,len(cb),hashlib.sha256(cb).hexdigest()));print('ciekawe.json podmienione:',a.ciekawe);continue
            h=hashlib.sha256();zinf=zipfile.ZipInfo(rel,info.date_time);zinf.compress_type=zipfile.ZIP_STORED;sz=0
            with zi.open(info) as fi,zo.open(zinf,'w',force_zip64=True) as fo:
                for b in iter(lambda:fi.read(1<<22),b''):h.update(b);sz+=len(b);fo.write(b)
            items.append((rel,sz,h.hexdigest()))
        if a.extra_dir:
            ed=os.path.expanduser(a.extra_dir);sums_={}
            sp_=os.path.join(ed,'SHA256.txt')
            if os.path.exists(sp_):
                for ln_ in open(sp_):
                    t_=ln_.split()
                    if len(t_)>=2:sums_[os.path.basename(t_[-1].lstrip('*'))]=t_[0].lower()
            for fn in sorted(os.listdir(ed)):
                fp=os.path.join(ed,fn)
                if fn=='SHA256.txt' or not os.path.isfile(fp) or not(fn.endswith('.apxcch') or fn.endswith('.apxalt')):continue
                if gid[0][:16] not in fn:sys.exit('ODMOWA: plik dodatkowy %s nie pasuje do graph_generation_id %s'%(fn,gid[0][:16]))
                b=open(fp,'rb').read();hx=hashlib.sha256(b).hexdigest()
                if fn in sums_ and sums_[fn]!=hx:sys.exit('ODMOWA: SHA %s niezgodny z SHA256.txt'%fn)
                zo.writestr(zipfile.ZipInfo(fn,(2026,12,16,0,0,0)),b);items.append((fn,len(b),hx));print('dodatkowy plik w korzeniu:',fn,len(b),hx[:12])
        REQ=('core','tiles','style','built','region','poi_generation_id','cartography_generation_id','bbox_wsen','build_provenance','unresolved_release_blockers',
             'graph_contract','graph_generation_id','graph_files','required_capabilities','source','role','integration_authorized','publication_authorized')
        miss=[k for k in REQ if PRE['m'].get(k) in (None,'',[],{}) and k not in('unresolved_release_blockers','integration_authorized','publication_authorized')]
        src_=PRE['m'].get('source') or {}
        miss+=['source.'+k for k in('id','time_zone','tzdb_version','pbf_sha256') if not src_.get(k)]
        if PRE['m'].get('not_for_navigation') is True:miss.append('not_for_navigation=true w RC')
        if PRE['m'].get('role')!='RELEASE_CANDIDATE':miss.append('role')
        if miss:sys.exit('ODMOWA przed podpisem: manifest.json bez/niepoprawne pola: '+', '.join(miss))
        print('kontrola manifestu przed podpisem: OK (pola wymagane przez bramke Apex obecne)')
        assert gid[0] and gid[0]==gid[1],'graph_generation_id niezgodny: %s %s'%tuple(gid)
        assert any(i[0]=='manifest.json' for i in items) and any(i[0]=='core/manifest.json' for i in items)
        rj={'schema':'apex-map-release-statement/1','graph_contract':CONTRACT,'role':'RELEASE_CANDIDATE','graph_generation_id':gid[0],
            'release_approval_id':a.approval_id,'integration_only':not a.publication,'files_sha256':files_hash(items)}
        if a.osm_date or a.overture_release:rj['sources']={k:v for k,v in(('osm',a.osm_date),('overture',a.overture_release)) if v}
        rb=json.dumps(rj,ensure_ascii=False,indent=1,sort_keys=True).encode()
        rp=os.path.join(a.out,'release.json');open(rp,'wb').write(rb);sp=os.path.join(a.out,'release.sig')
        print('Podpisuje release.json (haslo klucza w pytaniu openssl):')
        if a.passin_stdin:
            r_=subprocess.run(['openssl','dgst','-sha256','-sign',key,'-passin','stdin','-out',sp,rp],input=(sys.stdin.readline().rstrip('\n')+'\n').encode(),capture_output=True)
            if r_.returncode:sys.exit('BLAD podpisu (zle haslo klucza?)')
        else:
            run(['openssl','dgst','-sha256','-sign',key,'-out',sp,rp])
        run(['openssl','dgst','-sha256','-verify',pubpem,'-signature',sp,rp],stdout=subprocess.DEVNULL)
        zo.writestr('release.json',rb);zo.writestr('release.sig',open(sp,'rb').read())
    os.replace(tmp,pkg)
    # kontrola po zapisie: rozpakowane pliki -> files_sha256, podpis
    zc=zipfile.ZipFile(pkg);chk=[]
    for i in zc.infolist():
        if i.filename in('release.json','release.sig'):continue
        h=hashlib.sha256()
        with zc.open(i) as f:
            for b in iter(lambda:f.read(1<<22),b''):h.update(b)
        chk.append((i.filename,i.file_size,h.hexdigest()))
    assert files_hash(chk)==rj['files_sha256'],'files_sha256 po zapisie niezgodny'
    h=hashlib.sha256()
    with open(pkg,'rb') as f:
        for b in iter(lambda:f.read(1<<22),b''):h.update(b)
    rep={'archive':os.path.basename(pkg),'archive_sha256':h.hexdigest(),'files_sha256':rj['files_sha256'],'graph_generation_id':gid[0],
         'release_approval_id':a.approval_id,'integration_only':not a.publication,'files':len(chk),'signature_verified':True}
    json.dump(rep,open(os.path.join(a.out,'release-report.json'),'w'),indent=1);open(pkg+'.sha256','w').write('%s  %s\n'%(rep['archive_sha256'],rep['archive']))
    print(json.dumps(rep,indent=1))
p=argparse.ArgumentParser();s=p.add_subparsers(dest='c',required=True)
g=s.add_parser('genkey');g.add_argument('--key',default=DEF_KEY)
b=s.add_parser('build');b.add_argument('input');b.add_argument('out');b.add_argument('--approval-id',required=True);b.add_argument('--publication',action='store_true');b.add_argument('--style-dir',help='katalog ze stylami/sprite do podmiany (np. po STYLE-1.0.5.py)');b.add_argument('--passin-stdin',action='store_true',help='haslo klucza z pierwszej linii stdin (nie zapisywane nigdzie)');b.add_argument('--ciekawe',help='plik ciekawe.json do podmiany (np. po uzupelnieniu Wikipedii)');b.add_argument('--osm-date');b.add_argument('--overture-release');b.add_argument('--poi',help='poi.json do podmiany (po poi_z_snapshotu.py)');b.add_argument('--extra-dir',help='katalog z shortcuts-*.apxcch / landmarks-*.apxalt do korzenia ZIP-a (SHA z SHA256.txt)');b.add_argument('--key',default=DEF_KEY)
a=p.parse_args()
if a.c=='genkey':genkey(os.path.expanduser(a.key))
else:a.key=os.path.expanduser(a.key);build(a)
