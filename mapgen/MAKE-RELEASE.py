#!/usr/bin/env python3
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
                if rel=='manifest.json' and (d.get('source') or {}).get('kind')!='osm_pbf':sys.exit('ODMOWA: source.kind=%r, wymagane osm_pbf'%(d.get('source') or {}).get('kind'))
                if not isinstance(d.get('source'),dict):d['source']={}
                gid[0 if rel=='manifest.json' else 1]=d.get('graph_generation_id')
                b=json.dumps(d,ensure_ascii=False,indent=1,sort_keys=True).encode()
                zo.writestr(zipfile.ZipInfo(rel,info.date_time),b);items.append((rel,len(b),hashlib.sha256(b).hexdigest()));continue
            h=hashlib.sha256();zinf=zipfile.ZipInfo(rel,info.date_time);zinf.compress_type=zipfile.ZIP_STORED;sz=0
            with zi.open(info) as fi,zo.open(zinf,'w',force_zip64=True) as fo:
                for b in iter(lambda:fi.read(1<<22),b''):h.update(b);sz+=len(b);fo.write(b)
            items.append((rel,sz,h.hexdigest()))
        assert gid[0] and gid[0]==gid[1],'graph_generation_id niezgodny: %s %s'%tuple(gid)
        assert any(i[0]=='manifest.json' for i in items) and any(i[0]=='core/manifest.json' for i in items)
        rj={'schema':'apex-map-release-statement/1','graph_contract':CONTRACT,'role':'RELEASE_CANDIDATE','graph_generation_id':gid[0],
            'release_approval_id':a.approval_id,'integration_only':not a.publication,'files_sha256':files_hash(items)}
        rb=json.dumps(rj,ensure_ascii=False,indent=1,sort_keys=True).encode()
        rp=os.path.join(a.out,'release.json');open(rp,'wb').write(rb);sp=os.path.join(a.out,'release.sig')
        print('Podpisuje release.json (haslo klucza w pytaniu openssl):')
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
b=s.add_parser('build');b.add_argument('input');b.add_argument('out');b.add_argument('--approval-id',required=True);b.add_argument('--publication',action='store_true');b.add_argument('--key',default=DEF_KEY)
a=p.parse_args()
if a.c=='genkey':genkey(os.path.expanduser(a.key))
else:a.key=os.path.expanduser(a.key);build(a)
