#!/usr/bin/env python3
"""Niezalezna walidacja techniczna pakietu GRAPH2 LAB (tylko odczyt). Python 3.9+.
Uzycie: python3 VALIDATE-PACKAGE.py PAKIET.zip [OPERATOR_DIR]   (OPERATOR_DIR domyslnie ~/apex-ir-mac/op-r42)
Wynik: VALIDATION.json obok pakietu. Nie zmienia pakietu i niczego nie publikuje."""
import hashlib,json,os,sys,zipfile,time
z=sys.argv[1];op=os.path.expanduser(sys.argv[2] if len(sys.argv)>2 else '~/apex-ir-mac/op-r42')
R={'package':os.path.basename(z),'checks':{},'not_run':['native read of GRAPH2 in Apex on T797','admin_index_native_search','routing legality on device','Apex APK pin for this graph_generation_id']}
def chk(name,ok,detail=''):
    R['checks'][name]={'status':'PASS' if ok else 'FAIL','detail':detail};print(('PASS ' if ok else 'FAIL ')+name,detail,flush=True)
def sha_stream(f):
    h=hashlib.sha256()
    for b in iter(lambda:f.read(1<<20),b''):h.update(b)
    return h.hexdigest()
t0=time.time()
with open(z,'rb') as f:R['package_sha256']=sha_stream(f)
Z=zipfile.ZipFile(z);names=set(Z.namelist())
bad=Z.testzip();chk('zip_crc_all_members',bad is None,'first bad: %s'%bad if bad else '%d members'%len(names))
sums=Z.read('SHA256SUMS').decode().splitlines();mism=[];miss=[]
for line in sums:
    h,_,n=line.partition('  ')
    if n not in names:miss.append(n);continue
    with Z.open(n) as f:
        if sha_stream(f)!=h:mism.append(n)
chk('SHA256SUMS_vs_members',not mism and not miss,'entries=%d mismatch=%d missing=%d %s'%(len(sums),len(mism),len(miss),(mism+miss)[:3]))
lm=json.loads(Z.read('evidence/LAB-MANIFEST.json'))
chk('lab_flags_not_production',lm.get('publication_authorized') is False and lm.get('production_activation_authorized') is False and lm.get('lab_status') in ('LAB_UNVALIDATED','RELEASE_CANDIDATE'),'lab_status=%s publication_authorized=%s integration_authorized=%s'%(lm.get('lab_status'),lm.get('publication_authorized'),lm.get('integration_authorized')))
g=lm.get('national_gate_original',{})
chk('gate_pass_zero_blockers',g.get('status')=='PASS' and g.get('compiler_blockers')==0 and g.get('source_missing_members')==0,'status=%s blockers=%s missing=%s ignored=%s'%(g.get('status'),g.get('compiler_blockers'),g.get('source_missing_members'),g.get('source_missing_members_ignored')))
chk('warnings_policy_recorded',bool(g.get('warning_policy')) and 'evidence/NATIONAL-WARNINGS.jsonl' in names,'accepted_warnings=%s'%g.get('accepted_warnings'))
# graph inventory
gm=json.loads(Z.read('offline-map/core/manifest.json'))
files=gm.get('graph_files')
if files is None:chk('graph_inventory',False,'no graph_files in offline-map/core/manifest.json (keys: %s)'%list(gm)[:8])
else:
    bad=[];tot=0
    for it in files:
        n='offline-map/core/'+it['path'] if 'offline-map/core/'+it['path'] in names else None
        if n is None:
            cand=[x for x in names if x.endswith('/'+it['path'].split('/')[-1])]
            n=cand[0] if len(cand)==1 else None
        if n is None:bad.append(('missing',it['path']));continue
        with Z.open(n) as f:s=sha_stream(f)
        if s!=it['sha256'] or Z.getinfo(n).file_size!=it['bytes']:bad.append(('differs',it['path']))
        tot+=1
    chk('graph_files_match_inventory',not bad,'files=%d bad=%d %s'%(len(files),len(bad),bad[:3]))
    sys.path.insert(0,os.path.join(op,'graph/code/reference'))
    try:
        from graph2 import digest_inventory
        gid=digest_inventory(files)
        chk('graph_generation_id_recomputed',gid==gm.get('graph_generation_id')==lm.get('graph_generation_id'),gid)
    except Exception as e:chk('graph_generation_id_recomputed',False,'%s: %s'%(type(e).__name__,e))
chk('graph_counts_vs_gate',lm.get('edges')==g.get('edges')==15470122 and lm.get('groups')==g.get('groups'),'edges=%s groups=%s'%(lm.get('edges'),lm.get('groups')))
# map layers + styles
need=['offline-map/map.pmtiles','offline-map/poi.json','offline-map/ciekawe.json','offline-map/style.json','offline-map/sprite.json','offline-map/sprite.png','offline-map/sprite@2x.json','offline-map/sprite@2x.png']
chk('required_files_present',all(n in names for n in need),[n for n in need if n not in names])
spr=json.loads(Z.read('offline-map/sprite.json'));ids_ok=all(k in spr for k in ('sign-b20','sign-a7','sign-g3','sign-d18','sign-ford','sign-signal'))
chk('sprite_icons',ids_ok,sorted(spr))
st=json.loads(Z.read('offline-map/style-moto-day.json'));lid={l['id'] for l in st['layers']}
chk('style_layer_ids_kept',{'parking','parking-p','signals'}<=lid and st.get('sprite')=='__SPRITE__','sprite=%s ids_ok=%s'%(st.get('sprite'),{'parking','parking-p','signals'}<=lid))
used=set()
for l in st['layers']:
    v=(l.get('layout') or {}).get('icon-image')
    if isinstance(v,str):used.add(v)
chk('style_icons_exist_in_sprite',all(i in spr for i in used if not i.startswith('[')),sorted(used))
poi=json.loads(Z.read('offline-map/poi.json'));cie=json.loads(Z.read('offline-map/ciekawe.json'))
chk('poi_and_places_nonempty',len(poi)>0 and len(cie)>0,'poi=%d ciekawe=%d'%(len(poi),len(cie) if hasattr(cie,'__len__') else -1))
R['elapsed_s']=round(time.time()-t0);fails=[k for k,v in R['checks'].items() if v['status']!='PASS']
R['technical_validation']='PASS' if not fails else 'FAIL'
R['release_candidate_blockers']=fails+['NATIVE_READ_NOT_RUN (T797)','PIN_NOT_SET']
R['verdict']=('TECHNICAL_VALIDATION_PASS; RELEASE_CANDIDATE only after native read on T797 and APK pin' if not fails else 'TECHNICAL_VALIDATION_FAIL')
out=os.path.join(os.path.dirname(os.path.abspath(z)),'VALIDATION.json');json.dump(R,open(out,'w'),indent=1,ensure_ascii=False)
print('\n'+R['verdict']);print('zapisano',out)
