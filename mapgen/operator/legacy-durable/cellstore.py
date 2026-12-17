"""Private bounded working set for existing nonrouting NTT/NTA generators.
Objects are only serialized inside their originating process; no external pickle input.
"""
import collections, os, pickle, sqlite3, tempfile
from collections.abc import MutableMapping

class Store:
    def __init__(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='legacy-cells-',dir=os.environ['TMPDIR']);self.db=sqlite3.connect(os.path.join(self.tmp.name,'cells.sqlite'));self.db.execute('pragma cache_size=-16384');self.db.execute('pragma temp_store=FILE');self.db.execute('pragma mmap_size=0');self.n=0
    def table(self):self.n+=1;return 't'+str(self.n)
    def map(self,default=None):return DiskMap(self,self.table(),default)
    def appendmap(self):return AppendMap(self,self.table())
    def close(self):self.db.close();self.tmp.cleanup()

class DiskMap(MutableMapping):
    def __init__(self,s,t,default):
        self.s,self.t,self.default=s,t,default;self.cache=collections.OrderedDict();self.s.db.execute(f'create table {t}(seq integer primary key,k blob unique,v blob)')
    def k(self,k):return pickle.dumps(k,4)
    def write(self,k,v):self.s.db.execute(f'update {self.t} set v=? where k=?',(pickle.dumps(v,4),self.k(k)))
    def add_cache(self,k,v):
        self.cache[k]=v;self.cache.move_to_end(k)
        if len(self.cache)>16:
            a,b=self.cache.popitem(last=False);self.write(a,b)
        return v
    def __getitem__(self,k):
        if k in self.cache:self.cache.move_to_end(k);return self.cache[k]
        row=self.s.db.execute(f'select v from {self.t} where k=?',(self.k(k),)).fetchone()
        if row is not None:return self.add_cache(k,pickle.loads(row[0]))
        if self.default is None:raise KeyError(k)
        v=self.default();self[k]=v;return v
    def get(self,k,default=None):
        # defaultdict.get never creates a key.
        if k in self:return self[k]
        return default
    def __contains__(self,k):return k in self.cache or self.s.db.execute(f'select 1 from {self.t} where k=?',(self.k(k),)).fetchone() is not None
    def __setitem__(self,k,v):
        self.s.db.execute(f'insert into {self.t}(k,v) values(?,?) on conflict(k) do update set v=excluded.v',(self.k(k),pickle.dumps(v,4)));self.add_cache(k,v)
    def __delitem__(self,k):
        self.cache.pop(k,None)
        if not self.s.db.execute(f'delete from {self.t} where k=?',(self.k(k),)).rowcount:raise KeyError(k)
    def __iter__(self):
        for (k,) in self.s.db.execute(f'select k from {self.t} order by seq'):yield pickle.loads(k)
    def __len__(self):return self.s.db.execute(f'select count(*) from {self.t}').fetchone()[0]
    def clear(self):self.cache.clear();self.s.db.execute(f'delete from {self.t}')

class AppendMap:
    def __init__(self,s,t):
        self.s,self.t=s,t;self.s.db.execute(f'create table {t}(seq integer primary key,k blob,v blob)');self.s.db.execute(f'create index {t}_key on {t}(k,seq)')
    def __getitem__(self,k):return AppendProxy(self,pickle.dumps(k,4))
    def items(self):
        for (k,) in self.s.db.execute(f'select k from {self.t} group by k order by min(seq)'):
            yield pickle.loads(k), (pickle.loads(v) for (v,) in self.s.db.execute(f'select v from {self.t} where k=? order by seq',(k,)))
    def clear(self):self.s.db.execute(f'delete from {self.t}')
class AppendProxy:
    def __init__(self,owner,key):self.owner,self.key=owner,key
    def append(self,v):self.owner.s.db.execute(f'insert into {self.owner.t}(k,v) values(?,?)',(self.key,pickle.dumps(v,4)))
