"""HTTP adapter compatible with existing server.Base.send().
The caller supplies a trusted transport decision. Never infer HTTPS from client headers.
Not attached to the live Ingest class; activate only after transport and legacy integration review.
"""
import socket
from urllib.parse import urlsplit, parse_qsl
from route_v2 import PREFIX, MAX_BLOB, MAX_JSON, WireError


def try_handle(h, method, path, service, *, secure=False, enabled=False):
    bearer_ping = path == '/api/nav/ping' and bool(h.headers.get('Authorization'))
    if not (path.startswith(PREFIX) or bearer_ping):
        return False
    def reply(status, code):
        h.close_connection = True
        h.send(status, {'ok':False,'code':code})
        return True
    if not enabled or service is None:
        return reply(503, 'v2_unavailable')
    try:
        service.authenticate(h.headers.get('Authorization'), secure)
    except WireError as e:
        return reply(e.status,e.code)
    except (OSError,ValueError,RuntimeError,KeyError):
        return reply(503,'ledger_unavailable')
    # Reject ambiguous framing, and bound reads before memory allocation.
    if h.headers.get('Transfer-Encoding') or len(h.headers.get_all('Content-Length') or [])>1:
        return reply(400,'bad_framing')
    if len(h.headers.get_all('Authorization') or [])!=1:
        return reply(401,'unauthorized')
    # R8.2 saved-route endpoints: JSON only (MAX_JSON, never MAX_BLOB), no ambiguous headers/query.
    saved=path==PREFIX+'saved-routes' or path.startswith(PREFIX+'saved-route/')
    query=None
    if saved:
        if len(h.headers.get_all('Content-Type') or [])>1 or len(h.headers.get_all('X-Request-Id') or [])>1:
            return reply(400,'bad_request')
        if method=='PUT' and len(h.headers.get_all('X-Request-Id') or [])!=1:
            return reply(400,'bad_request')
        try:
            rq=urlsplit(getattr(h,'path',path)).query
            pairs=parse_qsl(rq,keep_blank_values=True,strict_parsing=True) if rq else []
            query=dict(pairs)
            if len(query)!=len(pairs):return reply(400,'bad_request')
        except ValueError:
            return reply(400,'bad_request')
    raw=b''
    length=h.headers.get('Content-Length')
    if method in ('PUT','POST'):
        if length is None: return reply(411,'length_required')
        if not length.isascii() or not length.isdecimal() or len(length)>10:
            return reply(400,'bad_framing')
        n=int(length);limit=MAX_BLOB if method=='PUT' and not saved else MAX_JSON
        if n>limit: return reply(413,'body_too_large')
        old=h.connection.gettimeout()
        try:
            h.connection.settimeout(30)
            raw=h.rfile.read(n)
            if len(raw)!=n:return reply(400,'truncated_body')
        except (OSError,socket.timeout):
            return reply(408,'read_timeout')
        finally:
            h.connection.settimeout(old)
    elif length not in (None,'0'):
        return reply(400,'bad_framing')
    status, body, extra=service.handle(method,path,h.headers,raw,secure=secure,query=query)
    extra=dict(extra);ctype=extra.pop('Content-Type','application/json')
    h.send(status,body,ctype,extra)
    return True
