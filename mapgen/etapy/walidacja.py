"""Etap 12: walidacja końcowej paczki (KONTRAKT.md p. 4 i 6).

Kontrole dawnego VALIDATE-PACKAGE-RC.py na paczce końcowej (pakiet.waliduj -> paczka/VALIDATION.json).
Dopiero po zaliczeniu wszystkich kontroli zapisuje BASE/biezaca.json (nieudana walidacja go nie dotyka)."""
import os

import pakiet
from silnik import BladEtapu, KOD_DIR, iso, jl, zapisz_biezaca

NAZWA = 'Walidacja końcowej paczki'
OCZEKIWANE_S = 300


def _sha(p):
    return pakiet.sha_pliku(p) if os.path.isfile(p) else None


def wejscia(ctx):
    P = ctx.params
    sk = jl(os.path.join(ctx.budowa, 'etapy', 'skladanie.json'), {}) or {}
    return {
        'paczka': _sha(os.path.join(ctx.paczka, pakiet.NAZWA_PACZKI)),
        'dowody': _sha(os.path.join(ctx.paczka, pakiet.NAZWA_DOWODOW)),
        'skladanie': [sk.get('wejscia_sha256'), sk.get('koniec')],
        'pakiet.py': _sha(os.path.join(KOD_DIR, 'pakiet.py')),
        'graph2.py': _sha(os.path.join(ctx.operator, 'graph', 'code', 'reference', 'graph2.py')),
        'approval_id': P.get('approval_id'),
        'integration_only': bool(P.get('integration_only', True)),
    }


def wykonaj(ctx):
    P = ctx.params
    ctx.szczegol('kontrole techniczne paczki końcowej')
    R = pakiet.waliduj(ctx.paczka, ctx.operator, approval_id=P.get('approval_id'),
                       integration_only=bool(P.get('integration_only', True)), log=ctx.log)
    fails = [k for k, v in R['checks'].items() if v['status'] != 'PASS']
    if R.get('technical_validation') != 'PASS':
        raise BladEtapu('walidacja nie przeszła (%d z %d kontroli FAIL: %s); szczegóły w %s'
                        % (len(fails), len(R['checks']), ', '.join(fails[:5]), os.path.join(ctx.paczka, pakiet.RAPORT_WALIDACJI)))
    zrodla = pakiet.oznacz_zrodla(jl(os.path.join(ctx.praca, 'poi-snapshot.json'), {}) or {},
                                  jl(os.path.join(ctx.praca, 'build-inputs.json'), {}) or {})
    pkg = os.path.join(ctx.paczka, pakiet.NAZWA_PACZKI)
    bz = {'id': ctx.id, 'paczka': pkg, 'sha256': R['package_sha256'], 'files_sha256': R['files_sha256'],
          'graph_generation_id': R.get('graph_generation_id'), 'zrodla': zrodla, 'czas': iso(),
          'release_approval_id': R.get('release_approval_id'), 'integration_only': R.get('integration_only'),
          'dowody': os.path.join(ctx.paczka, pakiet.NAZWA_DOWODOW), 'dowody_sha256': R.get('evidence_sha256')}
    zapisz_biezaca(ctx.base, bz)
    ctx.log('biezaca.json -> budowa %s, files_sha256 %s' % (ctx.id, R['files_sha256']))
    return {'szczegol': 'wszystkie kontrole PASS (%d); czeka na podpis' % len(R['checks']), 'files_sha256': R['files_sha256'],
            'package_sha256': R['package_sha256'], 'graph_generation_id': R.get('graph_generation_id'), 'zrodla': zrodla}
