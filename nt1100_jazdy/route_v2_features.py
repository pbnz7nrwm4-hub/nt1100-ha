"""P1 R5: revision-bound manual candidates, advisory traffic and explicit .trk association.
Only attached to WireService after explicit configuration; no legacy writes, no automatic routing,
no background network activity. All expensive operations run outside the ledger lock.
"""
from __future__ import annotations
import math
import json
import os
import stat
import re
import struct
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from route_integrity import HEADER, POINT, inspect_ntr, canonical, sha, Invalid, MAX_BLOB
from route_v2 import WireError, need, uid, integer, digest, strict_json, new_id, PREFIX

BASE_FIELDS = ('session_id','state_version','route_id','revision','blob_sha256','position','progress_index')
CONSTRAINTS = {'vehicle','variant','avoid','levels','skip','blocks','leg_profiles'}
VARIANTS = {'szybko':1,'kreto':3,'bardzo':4,'mix':5}
LEG_NAMES = {v:k for k,v in VARIANTS.items() if k!='mix'}
AVOID = {'gruntowe','szutrowe','platne','autostrady','promy'}
MAX_TRACK = 32*1024*1024
MAX_SAMPLES = 200000
MAX_COMPARISONS = 5000000
EARTH = 6371000.0


def number(v, lo, hi):
    need(type(v) in (float,int) and math.isfinite(v) and lo<=v<=hi)
    return float(v)


def coordinates(lat, lon):return number(lat,-90,90),number(lon,-180,180)


def xyz(p):
    lat,lon=map(math.radians,p);c=math.cos(lat)
    return (EARTH*c*math.cos(lon),EARTH*c*math.sin(lon),EARTH*math.sin(lat))


def dist(a,b):
    d=math.sqrt(sum((x-y)**2 for x,y in zip(xyz(a),xyz(b))))
    return 2*EARTH*math.asin(min(1,d/(2*EARTH)))


def decoded(blob):
    info=inspect_ntr(blob)
    rows=list(POINT.iter_unpack(memoryview(blob)[HEADER.size:HEADER.size+info['points']*14]))
    pts=[(x/1e6,y/1e6) for x,y,_,_ in rows];cum=[r[2] for r in rows]
    # NTR carries waypoint indices/leg code, not the original routing restrictions.
    return info,pts,cum


def position(j,now):
    need(isinstance(j,dict) and set(j)=={'lat','lon','sample_ts_ms','accuracy_m','source'})
    need(j['source'] in ('device_gnss','external_gnss'),'position_unconfirmed',409)
    ts=integer(j['sample_ts_ms']);need(now-15000<=ts<=now+2000,'position_stale',409)
    number(j['accuracy_m'],0,50)
    return coordinates(j['lat'],j['lon'])


def constraints(raw,info):
    need(isinstance(raw,dict) and set(raw)==CONSTRAINTS,'routing_context_required',409)
    need(raw['vehicle'] in ('moto','auto') and isinstance(raw['variant'],str) and raw['variant'] in VARIANTS,'routing_context_invalid')
    need(VARIANTS[raw['variant']]==info['variant'],'profile_mismatch',409)
    av,lv,skip,blocks,legs=(raw[k] for k in ('avoid','levels','skip','blocks','leg_profiles'))
    need(isinstance(av,list) and len(av)<=len(AVOID) and all(isinstance(v,str) and v in AVOID for v in av) and len(set(av))==len(av))
    need(isinstance(lv,dict) and set(lv)<=AVOID and all(type(v) is int and 1<=v<=5 for v in lv.values()))
    need(isinstance(skip,list) and len(skip)<=10 and isinstance(blocks,list) and len(blocks)<=20)
    for p in skip:
        need(isinstance(p,dict) and set(p)=={'lat','lon','r','name'} and isinstance(p['name'],str) and len(p['name'])<=40)
        coordinates(p['lat'],p['lon']);number(p['r'],200,8000)
    for p in blocks:
        need(isinstance(p,list) and len(p)==2);coordinates(*p)
    if raw['variant']=='mix':
        need(isinstance(legs,list) and len(legs)==len(info['waypoints']) and all(isinstance(v,str) and v in LEG_NAMES.values() for v in legs),'leg_profiles_unknown',409)
        need([VARIANTS[v] for v in legs]==[w['leg'] for w in info['waypoints']],'leg_profiles_mismatch',409)
    else:need(legs==[],'leg_profiles_mismatch',409)
    if raw['vehicle']=='auto':need(raw['variant']=='szybko','vehicle_profile_mismatch',409)
    return raw


class Features:
    def __init__(self,wire,nav,pack_ntr,track_root=None,*,traffic_enabled=False,clock=None,monotonic=None):
        self.w,self.nav,self.pack_ntr=wire,nav,pack_ntr
        self.track_root=Path(track_root) if track_root is not None else None
        self.traffic_enabled=traffic_enabled
        self.clock=clock or (lambda:int(time.time()*1000));self.monotonic=monotonic or time.monotonic
        self.plan_lock=threading.Lock();self.traffic_lock=threading.Lock()
        self.traffic_last=float('-inf');self.traffic_cache={}
        # Same provider implementation as legacy, deliberately no extra traffic calls by default.

    def _active(self,s,dev,j):
        st=self.w._state(s,dev)
        uid(j['session_id']);uid(j['route_id']);integer(j['revision'],1);digest(j['blob_sha256']);digest(j['state_version'])
        need((st['active_session_id'],st['state_version'],st['route_id'],st['revision'],st['blob_sha256']) ==
             (j['session_id'],j['state_version'],j['route_id'],j['revision'],j['blob_sha256']),'state_changed',409)
        rec=self.w._allowed_revision(s,dev,j['route_id'],j['revision'])
        need(rec['blob_sha256']==j['blob_sha256'],'ride_digest_mismatch',409)
        return self.w.ledger._checked_blob(rec)

    def _auth(self,headers,secure):
        return self.w._auth(self.w._load(),headers.get('authorization'),secure)

    def _prior(self,s,dev,action,request,raw):
        key=sha(canonical([dev,'wire/'+action,uid(request)]));prior=s['requests'].get(key)
        if prior is not None:
            need(prior['payload_sha256']==sha(raw),'idempotency_conflict',409)
            return dict(prior['result'],duplicate=True)
        return None

    def _position_on(self,j,pts):
        p=position(j['position'],self.clock());i=integer(j['progress_index'])
        need(i<len(pts) and dist(p,pts[i])<=250,'progress_mismatch',409)
        return p,i

    def candidate(self,h,raw,secure):
        j=strict_json(raw,BASE_FIELDS+('request_id','operation','next_waypoint','context'),('avoid_km','heading','target_variant'))
        req=uid(j['request_id']);op=j['operation'];need(op in ('detour','alternative'))
        # Serialize just R5 planning, not the ledger, and fail fast if busy.
        need(self.plan_lock.acquire(False),'planner_busy',429)
        try:
            with self.w.ledger.lock:
                s=self.w._load();dev=self.w._auth(s,h.get('authorization'),secure)
                prior=self._prior(s,dev,'candidate',req,raw)
                if prior:return prior
                blob=self._active(s,dev,j)
            info,pts,cum=decoded(blob);p,i=self._position_on(j,pts)
            ctx=constraints(j['context'],info);wps=info['waypoints'];k=integer(j['next_waypoint'])
            need(wps and all(w['kind']==1 for w in wps[:-1]) and wps[-1]['kind']==2 and wps[-1]['idx']==len(pts)-1 and k<len(wps),'waypoints_unknown',409)
            need(all(w['idx']<=i for w in wps[:k]) and wps[k]['idx']>=i,'waypoint_progress_mismatch',409)
            remaining=wps[k:];need(len(remaining)<=29,'too_many_waypoints',409)
            goals=[pts[w['idx']] for w in remaining]
            points=[{'lat':p[0],'lon':p[1],'name':'pozycja'}]+[{'lat':a,'lon':b,'name':'cel' if n==len(goals)-1 else 'via '+str(k+n+1)} for n,(a,b) in enumerate(goals)]
            variant=ctx['variant'];legs=ctx['leg_profiles'][k:] if variant=='mix' else None
            avoid_segment=None;alt_index=0
            if op=='detour':
                need('target_variant' not in j and 'avoid_km' in j)
                m=number(j['avoid_km'],1,20)*1000;end=i
                while end<len(pts)-1 and cum[end]-cum[i]<m:end+=1
                need(end-i>=6 and end<remaining[0]['idx'],'detour_conflicts_with_waypoint',409)
                avoid_segment=pts[i+2:end-1]
            else:
                need('avoid_km' not in j)
                if 'target_variant' in j:
                    need(variant!='mix' and j['target_variant'] in ('szybko','kreto','bardzo') and j['target_variant']!=variant,'profile_change_not_supported',409)
                    need(ctx['vehicle']!='auto' or j['target_variant']=='szybko','vehicle_profile_mismatch',409)
                    variant=j['target_variant']
                else:
                    need(variant!='mix' and len(points)==2,'alternative_not_supported',409)
                    alt_index=1
            heading=number(j['heading'],0,360) if 'heading' in j else None
            settings=self.nav.settings();need(settings.get('vehicle')==ctx['vehicle'],'vehicle_profile_mismatch',409)
            before=sha(canonical(settings))
            try:
                routes,errors=self.nav.plan(points,[variant],list(ctx['avoid']),'Objazd' if op=='detour' else 'Alternatywa',heading=heading,with_weather=False,legs=legs,skip=ctx['skip'],avoid_segment=avoid_segment,alt_index=alt_index,levels=ctx['levels'],blocks=ctx['blocks'])
            except Exception:
                raise WireError(502,'planner_unavailable') from None
            need(len(routes)==1,'planner_no_candidate',502)
            need(sha(canonical(self.nav.settings()))==before,'planner_settings_changed',409)
            route=dict(routes[0]);route.pop('id',None);route.pop('version',None)
            try:
                out=self.pack_ntr(route);ni,np,nc=decoded(out)
            except (Invalid,ValueError,TypeError,KeyError,OverflowError,struct.error):
                raise WireError(502,'invalid_candidate') from None
            need(ni['variant']==VARIANTS[variant] and len(ni['waypoints'])==len(goals),'candidate_profile_or_waypoints_mismatch',502)
            need(all(w['kind']==1 for w in ni['waypoints'][:-1]) and ni['waypoints'][-1]['kind']==2 and ni['waypoints'][-1]['idx']==len(np)-1 and dist(np[0],p)<=250,'candidate_geometry_mismatch',502)
            need(all(dist(np[w['idx']],g)<=250 for w,g in zip(ni['waypoints'],goals)),'candidate_geometry_mismatch',502)
            if legs:need([w['leg'] for w in ni['waypoints']]==[VARIANTS[v] for v in legs],'candidate_profile_or_waypoints_mismatch',502)
            need(ni['geometry_sha256']!=info['geometry_sha256'],'candidate_unchanged',409)
            with self.w.ledger.lock:
                s=self.w._load();need(self.w._auth(s,h.get('authorization'),secure)==dev,'unauthorized',401)
                prior=self._prior(s,dev,'candidate',req,raw)
                if prior:return prior
                self._active(s,dev,j) # reject stale results after plan; never install or replace active state
                def change():
                    # A proposal is a distinct immutable technical revision, not a rewrite of the base route.
                    rid=new_id();rec=self.w._revision_new(s,out,ni,'ha','technical',rid,0,req)
                    rec['candidate_parent']={k:j[k] for k in ('route_id','revision','blob_sha256','state_version','session_id')}
                    rec['routing_context_sha256']=sha(canonical(ctx));rec['manual_only']=True
                    rec['candidate_context']={'declared':ctx,'requested_variant':variant,'remaining_legs':legs,'next_waypoint':k,'progress_index':i,'operation':op,'avoid_km':j.get('avoid_km'),'position_ts_ms':j['position']['sample_ts_ms']}
                    s.setdefault('wire_candidates',{})[rid]={'device':dev,'revision':1,'parent':rec['candidate_parent']}
                    return {'ok':True,'candidate':{'route_id':rid,'revision':1,**{x:ni[x] for x in ('blob_sha256','geometry_sha256','axis_sha256','distance_m','time_s_quantized','time_known')},'base':rec['candidate_parent'],'manual_only':True,'routing_context':'client_declared','engine_generation_verified':False,'constraints_verified':False,'position_ts_ms':j['position']['sample_ts_ms'],'progress_index':i}}
                return self.w._txn(s,dev,'candidate',req,sha(raw),change)
        finally:self.plan_lock.release()

    def blob(self,h,path,secure):
        rid=uid(path[len(PREFIX+'route/candidate/'):-5])
        with self.w.ledger.lock:
            s=self.w._load();dev=self.w._auth(s,h.get('authorization'),secure)
            c=s.get('wire_candidates',{}).get(rid)
            need(c and c['device']==dev,'candidate_not_found',404)
            rec=self.w._record(s,rid,c['revision']);data=self.w.ledger._checked_blob(rec)
            return data,{'Content-Type':'application/octet-stream','X-Route-Id':rid,'X-Revision':str(c['revision']),'X-Blob-Sha256':rec['blob_sha256'],'X-Geometry-Sha256':rec['geometry_sha256'],'X-Axis-Sha256':rec['axis_sha256']}

    def advisory(self,h,raw,secure):
        j=strict_json(raw,BASE_FIELDS)
        with self.w.ledger.lock:
            s=self.w._load();dev=self.w._auth(s,h.get('authorization'),secure);blob=self._active(s,dev,j)
        info,pts,cum=decoded(blob);p,i=self._position_on(j,pts)
        def result(status,**kw):return {'ok':True,'status':status,'route_id':j['route_id'],'revision':j['revision'],'blob_sha256':j['blob_sha256'],'state_version':j['state_version'],'advisory_only':True,'automatic_allowed':False,'coverage':'unknown','provider_agreement':'unknown',**kw}
        if not self.traffic_enabled:return result('disabled',incidents=[])
        if not self.traffic_lock.acquire(False):return result('busy',incidents=[])
        try:
            key=(info['blob_sha256'],i);now=self.monotonic()
            cached=self.traffic_cache.get(key)
            if cached and now-cached[0]<150:status,items,observed=cached[1:]
            else:
                if now-self.traffic_last<150:return result('rate_limited',incidents=[])
                if not self.nav.has_traffic():return result('unavailable',incidents=[])
                self.traffic_last=now
                try:
                    v=self.nav.incidents_along(pts,cum,i,50000)
                    observed=integer(v.get('t'))*1000
                    need(self.clock()-150000<=observed<=self.clock()+2000,'traffic_stale',409)
                    need(isinstance(v['incidents'],list) and len(v['incidents'])<=10)
                    items=[]
                    for x in v['incidents']:
                        idx=integer(x.get('idx'));need(i<=idx<len(pts) and cum[idx]-cum[i]<=50000)
                        delay=integer(x.get('delay_s',0));closed=x.get('closed',False);need(type(closed) is bool)
                        if delay>=60 or closed:items.append({'idx':idx,'distance_m':cum[idx]-cum[i],'delay_s':delay,'closed':closed})
                    status='incidents_reported' if items else 'unknown_empty' # legacy parser lacks validated source/coverage proof
                except Exception:status,items,observed='unavailable',[],None
                self.traffic_cache={key:(now,status,items,observed)}
            with self.w.ledger.lock:
                s=self.w._load();need(self.w._auth(s,h.get('authorization'),secure)==dev,'unauthorized',401);self._active(s,dev,j)
            position(j['position'],self.clock())
            return result(status,incidents=items,observed_ts_ms=observed)
        finally:self.traffic_lock.release()

    def handle(self,method,path,headers,raw,secure):
        h={k.lower():v for k,v in headers.items()}
        try:
            with self.w.ledger.lock:
                dev=self._auth(h,secure)
                # Test profile never reaches candidate/traffic (fail closed; no isolation proof here).
                need(self.w.profile(self.w._load(),dev)!='test','test_profile_denied',403)
            if method=='GET' and path.startswith(PREFIX+'route/candidate/') and path.endswith('/blob'):
                data,extra=self.blob(h,path,secure);return 200,data,extra
            need(method=='POST','method_not_allowed',405)
            need(h.get('content-type','').split(';')[0].strip().lower()=='application/json','bad_content_type',415)
            if path==PREFIX+'route/candidate':return 200,self.candidate(h,raw,secure),{}
            if path==PREFIX+'traffic/advisory':return 200,self.advisory(h,raw,secure),{}
            raise WireError(404,'not_found')
        except WireError as e:return e.status,dict(ok=False,code=e.code,**e.extra),{}
        except (Invalid,OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError,RuntimeError):return 503,{'ok':False,'code':'feature_unavailable'},{}

    # Owner-only explicit association, never chosen automatically by timestamp.
    def _track(self,n):
        integer(n,1);need(n<=9999999 and self.track_root is not None,'track_unavailable',404)
        p=self.track_root/('%04d.trk'%n);q=self.track_root/('%04d.json'%n)
        def read(f,maxsize):
            need(f.is_file() and not f.is_symlink(),'track_unavailable',404)
            with os.fdopen(os.open(f,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0)), 'rb') as stream:
                a=os.fstat(stream.fileno());need(stat.S_ISREG(a.st_mode) and 0<a.st_size<=maxsize,'track_size_limit',413)
                b=stream.read(maxsize+1);c=os.fstat(stream.fileno())
            d=f.stat();key=lambda x:(x.st_dev,x.st_ino,x.st_size,x.st_mtime_ns)
            need(key(a)==key(c)==key(d) and len(b)==a.st_size,'track_changed',409)
            return b
        raw=read(p,MAX_TRACK);summary=read(q,65536)
        try:
            meta=json.loads(summary);start=int(datetime.strptime(meta['start'],'%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc).timestamp()*1000)
            samples=[];last=-1
            for line in raw.decode('utf-8').splitlines():
                if not line.strip():continue
                a=line.split(',');need(len(a)>=6,'invalid_track',422)
                pos=coordinates(float(a[0]),float(a[1]));t=number(float(a[5]),0,7*86400);ts=int(round(t*1000))
                need(pos!=(0,0) and ts>last,'invalid_track_timestamps',422);last=ts
                samples.append((start+ts,pos));need(len(samples)<=MAX_SAMPLES,'track_size_limit',413)
            need(len(samples)>=2,'invalid_track',422)
        except (ValueError,TypeError,KeyError,UnicodeError,OverflowError):raise WireError(422,'invalid_track') from None
        return {'ride_number':n,'track_sha256':sha(raw),'summary_sha256':sha(summary),'sample_count':len(samples)},samples

    def link(self,j):
        req=uid(j['request_id']);dev=uid(j['device_id']);sid=uid(j['session_id']);n=integer(j['ride_number'],1)
        offset=j['clock_offset_ms'];need(type(offset) is int and abs(offset)<=24*3600000)
        raw=canonical(j);sk=sha(canonical([dev,sid]));w=self.w
        with w.ledger.lock:
            s=w._load();need(w.profile(s,dev)!='test','test_profile_denied',403);prior=self._prior(s,'owner','track_link',req,raw)
            if prior:return prior
            session=s['rides'].get(sk);need(session and session['closed'] and session.get('close_reason')=='end','closed_session_required',409)
            ev=session['events'];need(len(ev)<=128,'analysis_limit',422);need(len(ev)>=2 and ev[0]['kind']=='start' and ev[-1]['kind']=='end','closed_session_required',409)
            stamp=sha(canonical(session));times=[x['client_ts_ms']+offset for x in ev]
            need(all(a<b for a,b in zip(times,times[1:])),'event_time_ambiguous',409)
            blobs=[];total_blob_bytes=0
            for e in ev[:-1]:
                rec=w._record(s,e['route_id'],e['revision']);need(rec['blob_sha256']==e['blob_sha256'],'ride_digest_mismatch',409)
                data=w.ledger._checked_blob(rec);total_blob_bytes+=len(data)
                need(total_blob_bytes<=64*1024*1024,'analysis_limit',422);blobs.append(data)
        ident,samples=self._track(n)
        need(samples[0][0]<=times[0]<times[-1]<=samples[-1][0],'track_session_no_coverage',409)
        segments=[];ix=0;budget=[MAX_COMPARISONS]
        for k,(e,blob) in enumerate(zip(ev[:-1],blobs)):
            info,pts,cum=decoded(blob);grid=point_grid(pts);total=on=0
            while ix<len(samples) and samples[ix][0]<times[k]:ix+=1
            while ix<len(samples) and (samples[ix][0]<times[k+1] or k==len(blobs)-1 and samples[ix][0]==times[k+1]):
                total+=1;on+=int(near_point(grid,samples[ix][1],budget));ix+=1
            segments.append({'seq':e['seq'],'route_id':e['route_id'],'revision':e['revision'],'blob_sha256':e['blob_sha256'],'from_ms':times[k],'to_ms':times[k+1],'samples':total,'within_50m':on,'percent':round(100*on/total,1) if total else None})
        need(any(x['samples'] for x in segments),'track_session_no_coverage',409)
        ident2,_=self._track(n);need(ident2==ident,'track_changed',409)
        with w.ledger.lock:
            s=w._load();prior=self._prior(s,'owner','track_link',req,raw)
            if prior:return prior
            need(sha(canonical(s['rides'].get(sk)))==stamp,'state_changed',409)
            def change():
                links=s.setdefault('track_links',{});need(sk not in links,'session_already_linked',409)
                need(not any(x['ride_number']==n and max(times[0],x['from_ms'])<=min(times[-1],x['to_ms']) for x in links.values()),'track_interval_overlap',409)
                record=dict(ident,device_id=dev,session_id=sid,session_sha256=stamp,clock_offset_ms=offset,from_ms=times[0],to_ms=times[-1],segments=segments,association='owner_confirmed',evidence='recorded_box_track_quality_unverified',metric='sample_within_50m_of_NTR_point',automatic=False)
                links[sk]=record;return {'ok':True,'link':record}
            return w._txn(s,'owner','track_link',req,sha(raw),change)

    def linked(self,j):
        sk=sha(canonical([uid(j['device_id']),uid(j['session_id'])]))
        with self.w.ledger.lock:
            s=self.w._load();r=s.get('track_links',{}).get(sk);need(r,'track_link_not_found',404)
            need(sha(canonical(s['rides'].get(sk)))==r['session_sha256'],'state_changed',409)
            for seg in r['segments']:self.w.ledger._checked_blob(self.w._record(s,seg['route_id'],seg['revision']))
        ident,_=self._track(r['ride_number']);need(all(r[k]==v for k,v in ident.items()),'track_changed',409)
        return {'ok':True,'link':r}


def point_grid(pts):
    grid={}
    for p in pts:
        q=xyz(p);key=tuple(math.floor(x/50) for x in q);grid.setdefault(key,set()).add(q)
    return grid


def near_point(grid,p,budget):
    q=xyz(p);key=tuple(math.floor(x/50) for x in q);chord2=(2*EARTH*math.sin(50/(2*EARTH)))**2
    for dx in (-1,0,1):
        for dy in (-1,0,1):
            for dz in (-1,0,1):
                for r in grid.get((key[0]+dx,key[1]+dy,key[2]+dz),()):
                    budget[0]-=1;need(budget[0]>=0,'analysis_limit',422)
                    if sum((a-b)**2 for a,b in zip(q,r))<=chord2:return True
    return False
