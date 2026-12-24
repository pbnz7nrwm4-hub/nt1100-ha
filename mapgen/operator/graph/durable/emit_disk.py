#!/usr/bin/env python3
"""Whole-domain external-memory GRAPH2 LAB emitter. No partitioned routing,
no changes to masks/relations. Original binary layouts and reader methods.
Disk state is private to this process; never trust it as a cached proof.
"""
import collections, gzip, hashlib, itertools, json, os, pathlib, sqlite3, sys, tempfile
P=pathlib.Path;H=P(__file__).resolve().parent
sys.path[:0]=[str(H.parent),str(H.parent/'code/reference'),str(H.parent/'code/generator')]
import graph2 as G
from ni_source_storage import SourceStorage
from country_emit import pinned,need,write,read,sha,CAP
import country_emit as original_country
sys.path.insert(0,str(H.parent.parent))
from build_inputs import read_spec

class JSONStream:
    def __init__(self,f):self.f=f;self.buf='';self.pos=0;self.dec=json.JSONDecoder();self.eof=False
    def fill(self):
        x=self.f.read(262144);self.buf=self.buf[self.pos:]+x;self.pos=0;self.eof=not x
    def peek(self):
        while True:
            while self.pos<len(self.buf) and self.buf[self.pos].isspace():self.pos+=1
            if self.pos<len(self.buf):return self.buf[self.pos]
            if self.eof:return ''
            self.fill()
    def take(self,c):need(self.peek()==c,'JSON expected '+c);self.pos+=1
    def value(self):
        need(bool(self.peek()),'unexpected JSON EOF')
        while True:
            try:
                x,e=self.dec.raw_decode(self.buf,self.pos)
                # Primitive number may be split across buffer boundary.
                if e==len(self.buf) and not self.eof:
                    self.fill();continue
                self.pos=e;return x
            except json.JSONDecodeError:
                if self.eof:raise
                self.fill()
    def array(self):
        self.take('[')
        if self.peek()!=']':
            while True:
                yield self.value()
                if self.peek()!=',':break
                self.take(',')
        self.take(']')
    def object(self):
        self.take('{');seen=set()
        if self.peek()!='}':
            while True:
                k=self.value();need(type(k) is str and k not in seen,'duplicate or invalid JSON key');seen.add(k);self.take(':')
                yield k,self.array() if self.peek()=='[' else self.value()
                if self.peek()!=',':break
                self.take(',')
        self.take('}');need(not self.peek(),'trailing JSON')

def jsondoc(path):
    with gzip.open(path,'rt',encoding='utf-8') as f:yield from JSONStream(f).object()

def compact(x):return json.dumps(x,ensure_ascii=False,separators=(',',':'))
def nodecell(x):return (x[0]//100000,x[1]//100000)
class IR:
    def __init__(self,path,db,m):
        self.db=db;self.meta={}
        # R4.2: optional bigger cache for scratch-only SQLite (results unchanged); default stays 32 MiB.
        _mib=os.environ.get('APEX_SQLITE_CACHE_MIB')
        if _mib:db.execute('pragma cache_size=-%d'%(int(_mib)*1024));db.execute('pragma synchronous=OFF');db.execute('pragma journal_mode=OFF')
        db.executescript('''pragma cache_size=-32768;pragma temp_store=FILE;pragma mmap_size=0;
        create table nodes(id integer primary key,lat integer,lon integer,clat integer,clon integer);
        create table raw(seq integer primary key,label text unique,way integer,i0 integer,i1 integer,src integer,dst integer,doc text);
        create table shortseen(seq text primary key);
        create table overlays(clat integer,clon integer,a integer,b integer,seq text);''')
        for k,v in jsondoc(path):
            if k=='nodes':
                def rows():
                    for n in v:
                        a,b=n['coord_e6'];yield (n['id'],a,b,a//100000,b//100000)
                db.executemany('insert into nodes values(?,?,?,?,?)',rows());db.commit()
            elif k=='edges':
                db.executemany('insert into raw(label,way,i0,i1,src,dst,doc) values(?,?,?,?,?,?,?)',((e['label'],e['way'],e['i0'],e['i1'],e['from'],e['to'],compact(e)) for e in v));db.commit()
            else:self.meta[k]=list(v) if not isinstance(v,(dict,str,int,float,bool,type(None))) else v
        need(self.meta['schema']=='apex-sr-ir-full/1' and self.meta['source']==m['source'] and self.meta['coverage']==m['condition_coverage_utc'],'IR metadata')
        db.executescript('''create table edges as select row_number() over(order by way,i0,i1,src,dst) eid,* from raw order by way,i0,i1,src,dst;
        create unique index edge_id on edges(eid);create unique index edge_label on edges(label);create unique index edge_key on edges(way,i0,i1,src,dst);create index edge_source on edges(src,eid);create index edge_seq on edges(seq);create index node_cell on nodes(clat,clon,id);drop table raw;''')
        self.n=db.execute('select count(*) from nodes').fetchone()[0];self.e=db.execute('select count(*) from edges').fetchone()[0]
        need(self.e==m['edges'] and all(len(self.meta[k])==m[k] for k in ('groups','conditions','access_rules')),'IR count mismatch')
        need(not db.execute('select 1 from edges e left join nodes a on a.id=e.src left join nodes b on b.id=e.dst where a.id is null or b.id is null limit 1').fetchone(),'IR dangling node')
    def rows(self):
        for (e,) in self.db.execute('select doc from edges order by seq'):yield json.loads(e)
    def coord(self,n):
        r=self.db.execute('select lat,lon from nodes where id=?',(n,)).fetchone();need(r is not None,'missing node');return r
    def eid(self,l):
        r=self.db.execute('select eid from edges where label=?',(l,)).fetchone();need(r is not None,'missing label '+l);return r[0]
    def edge(self,eid):
        r=self.db.execute('select doc from edges where eid=?',(eid,)).fetchone();need(r is not None,'unknown edge id');return json.loads(r[0])
    def outgoing(self,n):return [json.loads(e) for (e,) in self.db.execute('select doc from edges where src=? order by seq',(n,))]
    def labels(self):return self.db.execute('select label,eid from edges order by eid')
    def cells(self):return self.db.execute('select distinct clat,clon from nodes order by clat,clon')
    def shortcuts(self):
        # Same eligibility, ordering, witness construction and extra budget as
        # frozen Compiler.shortcuts; stream the two seed passes instead of lists.
        classes={1,2,3,4,5,6,11,12,13,14,15}
        mask=lambda e:e['access_mask'] & ~e['destination_mask']
        eligible=lambda e:bool(mask(e)) and e['road_class'] in classes
        def cross(e):return nodecell(self.coord(e['from']))!=nodecell(self.coord(e['to']))
        seeds=(e for e in self.rows() if eligible(e) and cross(e))
        extra=itertools.islice((e for e in self.rows() if eligible(e) and not cross(e) and len({x['to'] for x in self.outgoing(e['from']) if eligible(x)})>=3),12000)
        def add(path):
            labs=compact([e['label'] for e in path])
            if self.db.execute('insert or ignore into shortseen values(?)',(labs,)).rowcount:
                a,b=path[0]['from'],path[-1]['to'];self.db.execute('insert into overlays values(?,?,?,?,?)',(*nodecell(self.coord(a)),a,b,compact([self.eid(e['label']) for e in path])))
        for e in itertools.chain(seeds,extra):
            for x in sorted((x for x in self.outgoing(e['to']) if eligible(x) and mask(x)&mask(e) and x['to']!=e['from']),key=lambda x:x['label'])[:3]:
                path=[e,x];visited={e['from'],e['to'],x['to']};m=mask(e)&mask(x)
                while len(path)<16:
                    choices=[v for v in self.outgoing(path[-1]['to']) if v['to'] not in visited and eligible(v) and mask(v)&m]
                    if len(choices)!=1:break
                    v=choices[0];path.append(v);visited.add(v['to']);m&=mask(v)
                    if len(path) in (4,8):add(path)
                add(path)
        self.db.execute('create index overlay_cell on overlays(clat,clon)');self.db.commit()
        return self.db.execute('select count(*) from overlays').fetchone()[0]

def groups(ir):
    return sorted((g['relation'],g['kind'],g['condition'],g['mask'],tuple(sorted(tuple(ir.eid(l) for l in p) for p in g['patterns']))) for g in ir.meta['groups'])
def access(ir):return sorted((ir.eid(a['edge']),a['condition'],a['mask'],a['effect'],0) for a in ir.meta['access_rules'])

def emit_phase(ir,out,gate,m):
    core=out/'offline-reference/graph/core';core.mkdir(parents=True);graph=core.parent
    for la,lo in ir.cells():
        nr=[];er=[];pts=[];names=bytearray()
        for n,lat,lon in ir.db.execute('select id,lat,lon from nodes where clat=? and clon=? order by id',(la,lo)):
            es=ir.db.execute('select eid,doc from edges where src=? order by eid',(n,)).fetchall();nr.append((n,lat,lon,len(er),len(es)))
            for eid,doc in es:
                e=json.loads(doc);shape=[tuple(q) for q in e['shape_e6']];name=e.get('name','').encode();flags=e.get('flags',0);need(bool(flags&8)==(e['i1']<e['i0']),'reverse flag')
                er.append((eid,e['way'],e['i0'],e['i1'],e['to'],*nodecell(ir.coord(e['to'])),e['length_m'],e['speed_kmh'],e['road_class'],flags,e['surface'],e['priority'],e['curvature'],e['access_mask'],e['destination_mask'],len(pts),len(shape),len(names),len(name),0));pts+=shape;names+=name
        (core/f'g_{la}_{lo}.ntg2').write_bytes(G.cell_bytes(la,lo,nr,er,pts,bytes(names)))
    gs=[];ps=[];refs=[]
    for i,(relation,kind,cond,mask,patterns) in enumerate(groups(ir),1):
        gs.append((relation,i,cond,mask,kind,0,len(ps),len(patterns)))
        for p in patterns:ps.append((len(refs),len(p)));refs+=p
    (core/'maneuvers.ntm2').write_bytes(G.man_bytes(gs,ps,refs));del gs,ps,refs
    cs=[];iv=[]
    for i,c in enumerate(ir.meta['conditions'],1):
        ints=sorted(tuple(x) for x in c['intervals']);cs.append((i,c['kind'],len(iv),len(ints)));iv+=ints
    (core/'conditions.ntc2').write_bytes(G.cond_bytes(cs,iv,access(ir),*ir.meta['coverage']));del cs,iv
    shortcuts=ir.shortcuts()
    for la,lo in ir.db.execute('select distinct clat,clon from overlays order by clat,clon'):
        os_=[];refs=[]
        for a,b,p in sorted((a,b,tuple(json.loads(s))) for a,b,s in ir.db.execute('select a,b,seq from overlays where clat=? and clon=?',(la,lo))):os_.append((a,b,len(refs),len(p)));refs+=p
        (core/f'o_{la}_{lo}.nto2').write_bytes(G.ov_bytes(la,lo,os_,refs))
    inventory=[{'path':p.relative_to(graph).as_posix(),'bytes':p.stat().st_size,'sha256':sha(p)} for p in sorted(core.iterdir())]
    manifest={'schema':'apex-map-graph-manifest/2','version':2,'graph_contract':G.CONTRACT,'role':'SYNTHETIC_FIXTURE','required_capabilities':G.CAPS+([G.OVERLAY_CAP] if shortcuts else []),'graph_generation_id':G.digest_inventory(inventory),'graph_files':inventory,'source':{'kind':'synthetic','id':'POLAND-real-national-IR-reference-adapter-NOT_FOR_NAVIGATION','time_zone':'Europe/Warsaw','tzdb_version':m['source']['tzdb_version']},'condition_coverage_utc':ir.meta['coverage'],'publication_authorized':False,'integration_authorized':False,'lab_status':'LAB_UNVALIDATED','not_for_navigation':True,'production_gate':'NO_GO','unresolved_release_blockers':gate['compiler_blockers'],'actual_source':m['source'],'reference_adapter_only':True}
    write(graph/'manifest.json',manifest)
    with (graph/'edge-labels.json').open('x') as f:
        f.write('{\n');first=True
        for label,eid in ir.labels():
            if not first:f.write(',\n')
            first=False;f.write('  '+json.dumps(label)+': '+str(eid))
        f.write('\n}')
    write(out/'emission.json',{'graph_generation_id':manifest['graph_generation_id'],'nodes':ir.n,'edges':ir.e,'groups':len(ir.meta['groups']),'conditions':len(ir.meta['conditions']),'access_rules':len(ir.meta['access_rules']),'shortcuts':shortcuts,'binary_files':len(inventory),'status':'EMITTED_LAB_PENDING_STRUCTURAL_VALIDATION'})

def parity_phase(ir,out):
    # Each edge validated against full IR by globally assigned id, with a disk
    # uniqueness table. No use of the emitter's in-memory object graph.
    graph=out/'offline-reference/graph';mf=read(graph/'manifest.json');db=ir.db
    db.execute('create table seen_edges(id integer primary key)');db.execute('create table seen_nodes(id integer primary key)')
    n=0
    for p in sorted((graph/'core').glob('*.ntg2')):
        b=p.read_bytes();la,lo,nn,ne,np,ns,z=G.read_header(b,G.H,b'NTG2');nr,off=G.section(b,G.H.size,G.N,nn);er,off=G.section(b,off,G.E,ne);pts,off=G.section(b,off,G.P,np);names=b[off:off+ns];G.finish(b,off+ns)
        for nid,lat,lon,first,count in nr:
            need(ir.coord(nid)==(lat,lon),'node parity');db.execute('insert into seen_nodes values(?)',(nid,))
            for row in er[first:first+count]:
                eid=row[0];db.execute('insert into seen_edges values(?)',(eid,));e=ir.edge(eid);sp,sc,no,nl=row[16:20]
                expected=(eid,e['way'],e['i0'],e['i1'],e['to'],*nodecell(ir.coord(e['to'])),e['length_m'],e['speed_kmh'],e['road_class'],e.get('flags',0),e['surface'],e['priority'],e['curvature'],e['access_mask'],e['destination_mask'],sp,sc,no,nl,0)
                need(e['from']==nid and row==expected and pts[sp:sp+sc]==[tuple(x) for x in e['shape_e6']] and names[no:no+nl]==e.get('name','').encode(),'edge parity '+str(eid));n+=1
    need(n==ir.e and db.execute('select count(*) from seen_nodes').fetchone()[0]==ir.n,'incomplete parity')
    b=(graph/'core/maneuvers.ntm2').read_bytes();ng,np,nr,*_=G.read_header(b,G.MH,b'NTM2');gs,off=G.section(b,G.MH.size,G.G,ng);ps,off=G.section(b,off,G.PAT,np);rs,off=G.section(b,off,G.ID,nr);G.finish(b,off)
    actual=[(rel,kind,cid,mask,tuple(tuple(r[0] for r in rs[i:i+l]) for i,l in ps[first:first+cnt])) for rel,gid,cid,mask,kind,z,first,cnt in gs];need(actual==groups(ir),'group parity');del gs,ps,rs,actual
    b=(graph/'core/conditions.ntc2').read_bytes();nc,ni,na,start,end,z=G.read_header(b,G.CH,b'NTC2');cs,off=G.section(b,G.CH.size,G.C,nc);iv,off=G.section(b,off,G.I,ni);ac,off=G.section(b,off,G.A,na);G.finish(b,off)
    need([start,end]==ir.meta['coverage'] and [(k,iv[f:f+c]) for cid,k,f,c in cs]==[(c['kind'],sorted(tuple(i) for i in c['intervals'])) for c in ir.meta['conditions']],'condition parity');need(ac==access(ir),'access parity')
    with (graph/'edge-labels.json').open() as f:
        # Reader retains only a single JSON record plus the DB cursor. Verify
        # order/identity in lockstep; do not materialize the label dictionary.
        s=JSONStream(f);s.take('{')
        for label,eid in ir.labels():
            need(s.value()==label,'label mismatch');s.take(':');need(s.value()==eid,'edge id mismatch')
            if eid!=ir.e:s.take(',')
        s.take('}');need(not s.peek(),'label trailing data')
    write(out/'binary-ir-parity.json',{'status':'PASS_BINARY_IR_PARITY_ONLY','nodes':ir.n,'edges':n,'groups':ng,'conditions':nc,'access_rules':na,'graph_generation_id':mf['graph_generation_id']})

class DiskReference(G.Graph):
    """Use unchanged normative cell/condition/maneuver/overlay readers with
    disk node/edge dictionaries. Validation only; not a query router."""
    def __init__(self,root,caps,storage):
        self.manifest=G.check_manifest(root,caps);self.nodes=storage.mapping();self.edges=storage.mapping();self.out={};self.groups=[];self.conditions={};self.access={};self.overlays={};self.start_index={}
        for p in sorted((root/'core').glob('*.ntg2')):self._cell(p);self.out.clear()
        prev=None;count=0
        for eid,e in self.edges.sorted_int_items():
            count+=1;G.require(eid==count,'edge ids not dense');G.require(prev is None or prev<e['key'],'edge identity ordering');prev=e['key']
            G.require(e['to'] in self.nodes and self.nodes[e['to']][:2]==e['target_cell'],'dangling target/cell');G.require(e['shape'][0]==self.nodes[e['from']][2:] and e['shape'][-1]==self.nodes[e['to']][2:],'shape endpoint mismatch')
        self._conditions(root/'core/conditions.ntc2');G.require(list(self.coverage)==self.manifest['condition_coverage_utc'],'coverage mismatch');self._maneuvers(root/'core/maneuvers.ntm2');self.shortcut_count=0
        for p in sorted((root/'core').glob('*.nto2')):
            self._overlay(p);self.shortcut_count+=sum(map(len,self.overlays.values()));self.overlays.clear()
    def query(self,*a,**kw):raise RuntimeError('structural validator only')

def structural_phase(out,scratch):
    graph=out/'offline-reference/graph';e=read(out/'emission.json')
    with SourceStorage(scratch) as db:
        _mib=os.environ.get('APEX_SQLITE_CACHE_MIB')
        if _mib and hasattr(db,'db'):db.db.execute('pragma cache_size=-%d'%(int(_mib)*1024))
        g=DiskReference(graph,CAP,db);n=len(g.nodes);ed=len(g.edges);a=sum(map(len,g.access.values()));s=g.shortcut_count
        need((n,ed,len(g.groups),len(g.conditions),a,s)==tuple(e[k] for k in ('nodes','edges','groups','conditions','access_rules','shortcuts')),'reference count parity')
        write(out/'binary-reference-read.json',{'status':'PASS_BINARY_REFERENCE_STRUCTURAL_READ_ONLY','graph_generation_id':g.manifest['graph_generation_id'],'nodes':n,'edges':ed,'groups':len(g.groups),'conditions':len(g.conditions),'access_rules':a,'shortcuts':s,'native_apex_runtime':'NOT_RUN','routing_legality':'UNVALIDATED','publication_authorized':False,'integration_authorized':False,'backend':'DISK_REFERENCE_ORIGINAL_READERS'})

def main():
    phase,ip,op,sp=sys.argv[1:];ip=P(ip);op=P(op);sp=P(sp)
    spec=read_spec(os.environ["APEX_BUILD_SPEC"])
    # Only the approved source identity varies. Original code/TZIF/coverage pins remain frozen.
    original_country.PINS={**original_country.PINS,"poland":spec["poland"]}
    gate,m=pinned(ip)
    need(m["source"]["osm_release"]==spec["osm_release"] and m["source"]["snapshot_date"]==spec["snapshot_date"],"build snapshot identity")
    if phase=='structural':structural_phase(op,sp);return
    with tempfile.TemporaryDirectory(prefix='graph-ir-',dir=sp) as tmp:
        with sqlite3.connect(P(tmp)/'ir.sqlite') as db:
            ir=IR(ip/'ir-full.json.gz',db,m)
            if phase=='emit':emit_phase(ir,op,gate,m)
            elif phase=='parity':parity_phase(ir,op)
            else:raise ValueError(phase)
if __name__=='__main__':main()
