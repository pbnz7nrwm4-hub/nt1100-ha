"""Conservative supported subset of the frozen NTC2 contract. UTC intervals, exact minute boundaries.
No external dependency; pinned TZif file and version supplied by operator.
"""
import re, datetime as dt, functools
from zoneinfo import ZoneInfo
DAYS=('Mo','Tu','We','Th','Fr','Sa','Su')
UTC=dt.timezone.utc

def merge(intervals):
    out=[]
    for a,b in sorted(intervals):
        if a>=b: continue
        if out and a<=out[-1][1]:out[-1]=(out[-1][0],max(out[-1][1],b))
        else:out.append((a,b))
    return out

def subtract(a,b):
    result=[]
    for x,y in a:
        for p,q in b:
            if q<=x:continue
            if p>=y:break
            if p>x:result.append((x,min(p,y)))
            x=max(x,q)
            if x>=y:break
        if x<y:result.append((x,y))
    return result

def split_clauses(raw):
    # Split semicolons only outside parentheses; nested syntax is unsupported.
    parts=[];depth=0;last=0
    for i,c in enumerate(raw):
        if c=='(':depth+=1
        elif c==')':depth-=1
        elif c==';' and depth==0:parts.append(raw[last:i]);last=i+1
        if depth<0:raise ValueError('unbalanced conditional')
    if depth:raise ValueError('unbalanced conditional')
    parts.append(raw[last:]);out=[]
    for part in parts:
        if '@' not in part:raise ValueError('missing @')
        value,expr=map(str.strip,part.split('@',1))
        if expr.startswith('(') and expr.endswith(')'):expr=expr[1:-1].strip()
        if not value or not expr:raise ValueError('empty conditional')
        out.append((value,expr))
    return out

def parse(expr):
    expr=expr.strip()
    if expr=='24/7':return set(range(7)),None,[(0,1440)]
    days=set(range(7));dates=None;times=[(0,1440)];found=False
    # ISO date or inclusive range, optionally followed by days/times.
    m=re.match(r'^(\d{4}-\d{2}-\d{2})(?:\s*-\s*(\d{4}-\d{2}-\d{2}))?(?:\s+|$)',expr)
    if m:
        a=dt.date.fromisoformat(m[1]);b=dt.date.fromisoformat(m[2] or m[1]);
        if b<a:raise ValueError('date range')
        dates=(a,b);expr=expr[m.end():].strip();found=True
    m=re.match(r'^((?:Mo|Tu|We|Th|Fr|Sa|Su)(?:-(?:Mo|Tu|We|Th|Fr|Sa|Su))?(?:\s*,\s*(?:Mo|Tu|We|Th|Fr|Sa|Su)(?:-(?:Mo|Tu|We|Th|Fr|Sa|Su))?)*)(?:\s+|$)',expr)
    if m:
        days=set()
        for token in m[1].split(','):
            a,*b=token.strip().split('-');i=DAYS.index(a);j=DAYS.index(b[0]) if b else i
            days.update((i+k)%7 for k in range((j-i)%7+1))
        expr=expr[m.end():].strip();found=True
    if expr:
        times=[]
        for token in expr.split(','):
            m=re.fullmatch(r'(\d\d):(\d\d)-(\d\d):(\d\d)',token.strip())
            if not m:raise ValueError('unsupported time expression')
            h,mn,j,n=map(int,m.groups());a=h*60+mn;b=j*60+n
            if h>=24 or mn>=60 or j>24 or n>=60 or (j==24 and n) or a==b:raise ValueError('bad time range')
            times.append((a,b if b>a else b+1440))
        found=True
    if not found:raise ValueError('unsupported conditional')
    return days,dates,times

class Conditions:
    def __init__(self,start,end,tz):
        if start%60 or end%60 or start>=end:raise ValueError('coverage must align minutes')
        self.start,self.end,self.tz=start,end,tz;self.rows=[];self.index={}
    @functools.lru_cache(maxsize=256)
    def intervals(self,expr):
        days,dates,times=parse(expr)
        if days==set(range(7)) and dates is None and times==[(0,1440)]:return [(self.start,self.end)]
        def active(d,m):
            for a,b in times:
                for shift in (0,1) if b>1440 else (0,):
                    dd=d-dt.timedelta(days=shift); mm=m+1440*shift
                    if a<=mm<b and dd.weekday() in days and (dates is None or dates[0]<=dd<=dates[1]):return True
            return False
        out=[];beg=None
        # Iterate UTC, not local time: both folds represented, gaps absent.
        for t in range(self.start,self.end,60):
            local=dt.datetime.fromtimestamp(t,self.tz);yes=active(local.date(),local.hour*60+local.minute)
            if yes and beg is None:beg=t
            elif not yes and beg is not None:out.append((beg,t));beg=None
        if beg is not None:out.append((beg,self.end))
        return out
    def id(self,intervals=None,unknown=False):
        key=(2,()) if unknown else (1,tuple(merge(intervals or [])))
        if key not in self.index:
            self.index[key]=len(self.rows)+1;self.rows.append({'kind':key[0],'intervals':key[1]})
        return self.index[key]
