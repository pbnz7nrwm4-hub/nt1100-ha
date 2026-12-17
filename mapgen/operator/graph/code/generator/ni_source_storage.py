"""Private per-worker SQLite backing for source parser containers.

Storage only: no parsing, policy, source filtering, admission or proof decisions.
No pre-fork data, no shared cache, no persistent index trusted as evidence.
Every allocation is made by the caller inside the existing unit account.
The caller owns the lifetime; on forced worker stop the private directory may
remain for diagnosis. A fresh worker never opens an old database.
"""
import json
import marshal
import sqlite3
import tempfile
from collections.abc import MutableMapping, Mapping
from pathlib import Path


class SourceStorage:
    def __init__(self, directory=None):
        self._tmp = tempfile.TemporaryDirectory(prefix='ni-source-', dir=directory)
        try:
            self.db = sqlite3.connect(Path(self._tmp.name) / 'source.sqlite')
            self.db.execute('pragma cache_size=-8192')
            self.db.execute('pragma temp_store=FILE')
            self.db.execute('pragma mmap_size=0')
            self.db.execute('pragma journal_mode=DELETE')
            self._next = 0
            self.closed = False
        except BaseException:
            if hasattr(self, 'db'):
                self.db.close()
            self._tmp.cleanup()
            raise

    def mapping(self):
        if self.closed:
            raise RuntimeError('source storage closed')
        self._next += 1
        table = 'm' + str(self._next)
        self.db.execute(f'create table {table}(seq integer primary key, k text unique not null, v blob not null)')
        return _Map(self, table)

    def compiler_edges(self):
        self._next += 1
        return _CompilerEdges(self, "e" + str(self._next))

    def close(self):
        if not self.closed:
            self.closed = True
            try:
                self.db.close()
            finally:
                self._tmp.cleanup()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class _Map(MutableMapping):
    """Dict-compatible order and detached plain values, not an object cache.

    Parser keys are ints or (kind, int); values are plain XML-derived primitives.
    Marshal is used only for the private in-process database we created, never
    for an externally supplied database, and preserves tuples without ambiguity.
    """
    def __init__(self, owner, table):
        self.owner, self.table = owner, table

    @staticmethod
    def _key(k):
        if type(k) in (int, str) or (type(k) is tuple and len(k) == 2 and
                              type(k[0]) is str and type(k[1]) is int):
            return json.dumps(k, ensure_ascii=False, separators=(',', ':'))
        raise KeyError(k)

    @staticmethod
    def _decode(k):
        v = json.loads(k)
        return tuple(v) if isinstance(v, list) else v

    def __len__(self):
        return self.owner.db.execute(f'select count(*) from {self.table}').fetchone()[0]

    def __iter__(self):
        for (k,) in self.owner.db.execute(f'select k from {self.table} order by seq'):
            yield self._decode(k)

    def items(self):
        for k, v in self.owner.db.execute(f'select k,v from {self.table} order by seq'):
            yield self._decode(k), marshal.loads(v)

    def sorted_int_items(self):
        # Only parser tables with integer keys use this operation. Numeric order
        # matches sorted(dict.items()) without materializing values in RAM.
        for k, v in self.owner.db.execute(f"select k,v from {self.table} order by cast(k as integer)"):
            yield int(k), marshal.loads(v)

    def values(self):
        for (v,) in self.owner.db.execute(f'select v from {self.table} order by seq'):
            yield marshal.loads(v)

    def __contains__(self, key):
        try:
            k = self._key(key)
        except KeyError:
            return False
        return self.owner.db.execute(f'select 1 from {self.table} where k=?', (k,)).fetchone() is not None

    def __getitem__(self, key):
        row = self.owner.db.execute(f'select v from {self.table} where k=?', (self._key(key),)).fetchone()
        if row is None:
            raise KeyError(key)
        return marshal.loads(row[0])

    def __setitem__(self, key, value):
        self.owner.db.execute(f'insert into {self.table}(k,v) values(?,?) on conflict(k) do update set v=excluded.v',
                              (self._key(key), marshal.dumps(value, 2)))

    def __delitem__(self, key):
        if not self.owner.db.execute(f'delete from {self.table} where k=?', (self._key(key),)).rowcount:
            raise KeyError(key)


class _CompilerEdges:
    """One private table of immutable compiler occurrences, with exact ordinal
    iteration and full way/in/out indexes. No filtering, no candidate data.
    Used only by SourceModel's pre-SR compiler; mutable SR compiler paths retain
    their original in-memory containers.
    """
    def __init__(self, owner, table):
        self.owner, self.table = owner, table
        db = owner.db
        db.execute(f"""create table {table}(
            seq integer primary key, label text unique not null,
            way integer not null, src integer not null, dst integer not null,
            edge blob not null, potential integer not null, evidence blob not null)""")
        for col in ('way', 'src', 'dst'):
            db.execute(f'create index {table}_{col} on {table}({col},seq)')
        self.byway = _EdgeIndex(self, 'way')
        self.byout = _EdgeIndex(self, 'src')
        self.byin = _EdgeIndex(self, 'dst')
        self.potential = _EdgeField(self, 'potential')
        self.edge_source = _EdgeField(self, 'evidence')

    def add(self, e, potential, evidence):
        self.owner.db.execute(f'insert into {self.table}(label,way,src,dst,edge,potential,evidence) values(?,?,?,?,?,?,?)',
                              (e['label'], e['way'], e['from'], e['to'], marshal.dumps(e, 2),
                               potential, marshal.dumps(evidence, 2)))

    def __len__(self):
        return self.owner.db.execute(f'select count(*) from {self.table}').fetchone()[0]

    def __iter__(self):
        for (v,) in self.owner.db.execute(f'select edge from {self.table} order by seq'):
            yield marshal.loads(v)


class _EdgeIndex(Mapping):
    def __init__(self, store, col):
        self.store, self.col = store, col

    def __getitem__(self, k):
        # Original defaultdict(list) returned [] for absent keys.
        return [marshal.loads(v) for (v,) in self.store.owner.db.execute(
            f'select edge from {self.store.table} where {self.col}=? order by seq', (k,))]

    def get(self, k, default=None):
        rows = self[k]
        return rows if rows else default

    def __iter__(self):
        for (k,) in self.store.owner.db.execute(f'select distinct {self.col} from {self.store.table}'):
            yield k

    def __len__(self):
        return self.store.owner.db.execute(f'select count(distinct {self.col}) from {self.store.table}').fetchone()[0]

    def __contains__(self, k):
        return self.store.owner.db.execute(f'select 1 from {self.store.table} where {self.col}=? limit 1',
                                           (k,)).fetchone() is not None


class _EdgeField(Mapping):
    def __init__(self, store, col):
        self.store, self.col = store, col

    def __getitem__(self, k):
        row = self.store.owner.db.execute(f'select {self.col} from {self.store.table} where label=?', (k,)).fetchone()
        if row is None:
            raise KeyError(k)
        return row[0] if self.col == 'potential' else marshal.loads(row[0])

    def __iter__(self):
        for (k,) in self.store.owner.db.execute(f'select label from {self.store.table} order by seq'):
            yield k

    def __len__(self):
        return len(self.store)
