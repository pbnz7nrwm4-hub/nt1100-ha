"""D6 candidate: single atomic attempt budget for provider calls.
No network, no keys, no automatic initialization in normal use. Limits are owner
configuration, not claims about provider billing. One DB per shared account domain.
Call reserve immediately BEFORE each actual HTTP attempt; never refund uncertainty.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import re
import sqlite3
import time

PROVIDERS = frozenset({'tomtom', 'here'})
KINDS = frozenset({'incidents', 'routing'})

@dataclass(frozen=True)
class Limit:
    account: str       # opaque non-secret administrative quota group, NOT API key
    monthly: int      # total across all kinds
    daily: int | None = None
    incidents_monthly: int | None = None
    routing_monthly: int | None = None

    def __post_init__(self):
        if not isinstance(self.account,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,48}',self.account):
            raise ValueError('invalid quota group')
        for name in ('monthly','daily','incidents_monthly','routing_monthly'):
            v=getattr(self,name)
            if v is None and name!='monthly':continue
            if type(v) is not int or not 0<=v<=10**9:raise ValueError('invalid quota limit')

@dataclass(frozen=True)
class Reservation:
    allowed: bool
    reason: str
    monthly_used: int | None = None
    daily_used: int | None = None
    kind_used: int | None = None

class TrafficBudget:
    def __init__(self,path,limits,*,clock=time.time):
        self.path=Path(path).absolute();self.limits=dict(limits);self.clock=clock
        if not self.limits or not set(self.limits)<=PROVIDERS or not all(isinstance(v,Limit) for v in self.limits.values()):raise ValueError('invalid provider policy')
        self.policy=hashlib.sha256(json.dumps({k:vars(v) for k,v in sorted(self.limits.items())},sort_keys=True,separators=(',',':')).encode()).hexdigest()

    def _connect(self):
        # mode=rw is critical: lost DB must not silently reset quota.
        if self.path.is_symlink() or not self.path.is_file():raise OSError('quota store unavailable')
        c=sqlite3.connect(self.path.as_uri()+'?mode=rw',uri=True,timeout=5,isolation_level=None)
        c.execute('PRAGMA synchronous=FULL');return c

    def initialize_empty(self):
        """Explicit first provision only. Never call automatically on missing store.
        Starting at zero is valid ONLY before any calls in this accounting period,
        or with a separately reconciled migration. No migration from legacy counts here.
        """
        import os
        fd=os.open(self.path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(fd)
        c=self._connect()
        try:
            c.execute('BEGIN IMMEDIATE')
            c.execute('CREATE TABLE meta (id INTEGER PRIMARY KEY CHECK(id=1), policy TEXT NOT NULL, last_day TEXT NOT NULL)')
            c.execute('CREATE TABLE usage (provider TEXT NOT NULL, account TEXT NOT NULL, period TEXT NOT NULL, kind TEXT NOT NULL, n INTEGER NOT NULL CHECK(n>=0), PRIMARY KEY(provider,account,period,kind))')
            c.execute('INSERT INTO meta VALUES (1,?,?)',(self.policy,''));c.execute('COMMIT')
        finally:c.close()

    def reserve(self,provider,kind):
        if provider not in self.limits or kind not in KINDS:return Reservation(False,'unconfigured')
        lim=self.limits[provider]
        try:
            now=datetime.fromtimestamp(self.clock(),timezone.utc);day=now.date().isoformat();month=day[:7]
            c=self._connect()
            try:
                c.execute('BEGIN IMMEDIATE')
                row=c.execute('SELECT policy,last_day FROM meta WHERE id=1').fetchone()
                if row is None or row[0]!=self.policy:return Reservation(False,'policy_mismatch')
                if day<row[1]:return Reservation(False,'clock_rollback')
                # Record observed day even on budget denial so rolling the clock back cannot reopen it.
                c.execute('UPDATE meta SET last_day=? WHERE id=1',(day,))
                def count(period,k):
                    r=c.execute('SELECT n FROM usage WHERE provider=? AND account=? AND period=? AND kind=?',(provider,lim.account,period,k)).fetchone()
                    return r[0] if r else 0
                m=count(month,'total');d=count(day,'total');k=count(month,kind);cap=getattr(lim,kind+'_monthly')
                reason='monthly_limit' if m>=lim.monthly else 'daily_limit' if lim.daily is not None and d>=lim.daily else 'kind_limit' if cap is not None and k>=cap else None
                if reason:
                    c.execute('COMMIT');return Reservation(False,reason,m,d,k)
                for period,category in ((month,'total'),(day,'total'),(month,kind)):
                    c.execute('INSERT INTO usage VALUES (?,?,?,?,1) ON CONFLICT(provider,account,period,kind) DO UPDATE SET n=n+1',(provider,lim.account,period,category))
                c.execute('COMMIT');return Reservation(True,'reserved',m+1,d+1,k+1)
            finally:c.close()
        except (sqlite3.Error,OSError,ValueError,TypeError,OverflowError):return Reservation(False,'store_unavailable')
