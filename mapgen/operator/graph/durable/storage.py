"""Private disk-backed compiler storage. No access-policy or source changes."""
import collections, json, marshal, os, sqlite3
from collections.abc import Mapping, MutableMapping
from ni_source_storage import SourceStorage, _CompilerEdges, _EdgeField

class Counter:
    def __init__(self, owner):
        self.db=owner.db
        self.db.execute('create table node_counts(n integer primary key, c integer not null)')
    def update(self, refs):
        self.db.executemany('insert into node_counts values(?,1) on conflict(n) do update set c=c+1', ((n,) for n in refs))
    def __getitem__(self,n):
        r=self.db.execute('select c from node_counts where n=?',(n,)).fetchone()
        return r[0] if r else 0

class Potential(_EdgeField):
    def __setitem__(self,k,v):
        if self.store.owner.db.execute(f'update {self.store.table} set potential=? where label=?',(v,k)).rowcount != 1:raise KeyError(k)

class Labels(Mapping):
    def __init__(self,store):self.s=store
    def __getitem__(self,k):
        r=self.s.owner.db.execute(f'select edge from {self.s.table} where label=?',(k,)).fetchone()
        if r is None:raise KeyError(k)
        return marshal.loads(r[0])
    def __iter__(self):
        for (k,) in self.s.owner.db.execute(f'select label from {self.s.table} order by seq'):yield k
    def __len__(self):return len(self.s)

class Edges(_CompilerEdges):
    def __init__(self,owner,table):
        super().__init__(owner,table);self.potential=Potential(self,'potential');self.labels=Labels(self)
    def update_edge(self,e):
        if self.owner.db.execute(f'update {self.table} set edge=? where label=?',(marshal.dumps(e,2),e['label'])).rowcount!=1:raise KeyError(e['label'])
    def graph_nodes(self):
        for (n,) in self.owner.db.execute(f'select src from {self.table} union select dst from {self.table} order by 1'):yield n

class DiskLedger:
    """Ordered, append-only list of ledger rows kept on the LAB volume.

    Exactness: a row is spooled (marshal, lossless for the plain dict/list/tuple/str/int/bool/None values the
    compiler records) at append time only if nothing can change it later. Relation rows and every BLOCK_*
    row stay live in memory (source resolution and the emitter mutate exactly those, in place); a position
    marker in the spool says where each live row belongs. Iteration therefore yields the same rows, in the
    same order and with the same final content, as the original list. Only memory use differs."""
    def __init__(self, directory):
        self._path=os.path.join(directory,'ledger.spool');self._w=open(self._path,'wb');self._live=[];self._n=0
    @staticmethod
    def _keep(row):return row['kind']=='relation' or row['status'].startswith('BLOCK')
    def append(self,row):
        if self._keep(row):self._live.append(row);marshal.dump(None,self._w,2)
        else:marshal.dump(row,self._w,2)
        self._n+=1
    def __len__(self):return self._n
    def __iter__(self):
        self._w.flush();live=iter(self._live)
        with open(self._path,'rb') as r:
            for _ in range(self._n):
                x=marshal.load(r);yield next(live) if x is None else x

class Storage(SourceStorage):
    def __init__(self, directory=None):
        super().__init__(directory)
        # LAB scratch only (private, disposable, never trusted as evidence). With a large national database the 8 MiB
        # default cache sends every lookup to the LAB volume (measured on CT100: ~0.4 MB/s, 16% CPU, 4 h in one stage).
        # APEX_SQLITE_CACHE_MIB gives SQLite its own cache inside the memory scope; synchronous/journal off removes
        # fsync and rollback-journal write amplification. Results are unchanged; a crash just discards the scratch.
        mib=os.environ.get('APEX_SQLITE_CACHE_MIB')
        if mib:
            self.db.execute('pragma cache_size=-%d'%(int(mib)*1024));self.db.execute('pragma synchronous=OFF');self.db.execute('pragma journal_mode=OFF')

    def compiler_edges(self):
        self._next+=1;return Edges(self,'e'+str(self._next))
    def counter(self):return Counter(self)
    def ledger(self):return DiskLedger(self._tmp.name)

# An ordered JSON object with streamed arrays. The fields, JSON encoding,
# array order, gzip header and hashes are identical to the frozen writer.
def ir_json(path, fields, arrays):
    import gzip,io
    enc=json.JSONEncoder(ensure_ascii=False,sort_keys=True,separators=(',',':'))
    with io.TextIOWrapper(gzip.GzipFile(path,'wb',mtime=0),encoding='utf-8') as f:
        f.write('{')
        for i,k in enumerate(sorted(set(fields)|set(arrays))):
            if i:f.write(',')
            f.write(enc.encode(k)+':')
            if k in arrays:
                f.write('[')
                for j,v in enumerate(arrays[k]):
                    if j:f.write(',')
                    f.write(enc.encode(v))
                f.write(']')
            else:f.write(enc.encode(fields[k]))
        f.write('}')
