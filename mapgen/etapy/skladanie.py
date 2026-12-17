"""Etap 11: składanie paczki (KONTRAKT.md p. 4 i 6).

1. operator/assemble.py na ctx.praca (bez zmian w kodzie operatora) -> pakiet LAB (ZIP) w ctx.praca.
   assemble.py PRZENOSI pliki (graf do offline-map/core, IR do evidence/NATIONAL-*) i otwiera część plików w trybie 'xb',
   więc w jednym katalogu praca działa dokładnie raz. Udany wynik jest zapamiętany w praca/.skladanie-lab.json razem
   z tożsamością etapów 2–10 (piszących do praca/); ponowne składanie (np. po zmianie approval_id) używa tego samego pakietu LAB.
2. pakiet.zloz(): układ końcowy w <budowa>/paczka/ (bez release.json/release.sig) + ZIP dowodów.
Style, poi.json, ciekawe.json niczego tu nie podmieniają: powstają u źródła w etapach 8–10."""
import hashlib
import json
import os
import sys

import pakiet
from etapy import KLUCZE
from silnik import BladEtapu, KOD_DIR, jl

NAZWA = 'Składanie paczki'
OCZEKIWANE_S = 900
ZNACZNIK = '.skladanie-lab.json'


def _poprzednicy(ctx):
    """Tożsamość etapów, które PISZĄ do praca/ (2–10). Kontrola wstępna (etap 1) do niej nie należy: niczego w praca/ nie tworzy
    i przy każdym wznowieniu wykonuje się od nowa (inna lista zasobów, zmienione params), więc z nią każde „Wznów” po assemble.py
    kończyłoby się odmową „zbuduj od nowa”, także po samej poprawce approval_id."""
    w = {}
    for k in KLUCZE[KLUCZE.index('kontrola_wstepna') + 1:KLUCZE.index('skladanie')]:
        e = jl(os.path.join(ctx.budowa, 'etapy', k + '.json'), {}) or {}
        w[k] = [e.get('stan'), e.get('wejscia_sha256'), e.get('koniec')]
    return w


def _sha(p):
    return pakiet.sha_pliku(p) if os.path.isfile(p) else None


def wejscia(ctx):
    # Tożsamość etapów 2–10 (ich wejścia i chwila zakończenia: każde ponowne wykonanie wcześniejszego etapu ją zmienia)
    # zamiast sum plików w praca/, bo assemble.py te pliki przenosi i suma po składaniu byłaby inna niż przed nim.
    P = ctx.params
    return {
        'etapy_2_10': hashlib.sha256(json.dumps(_poprzednicy(ctx), sort_keys=True).encode()).hexdigest(),
        'assemble.py': _sha(os.path.join(ctx.operator, 'assemble.py')),
        'pakiet.py': _sha(os.path.join(KOD_DIR, 'pakiet.py')),
        'approval_id': P.get('approval_id'),
        'integration_only': bool(P.get('integration_only', True)),
        'extra_dir': pakiet.tozsamosc_dodatkowych(P.get('extra_dir')),
    }


def _po_assemble_w_polowie(praca):
    """True, gdy assemble.py już coś przeniósł (katalogu praca nie da się złożyć drugi raz)."""
    if os.path.exists(os.path.join(praca, 'evidence', 'NATIONAL-pre-generation-gate.json')):
        return True
    g = os.path.join(praca, 'graph-emission', 'offline-reference', 'graph')
    gm = jl(os.path.join(g, 'manifest.json'), {}) or {}
    for x in gm.get('graph_files') or []:
        if not os.path.exists(os.path.join(g, x['path'])) and os.path.exists(os.path.join(praca, 'offline-map', x['path'])):
            return True
    return False


def wykonaj(ctx):
    P = ctx.params
    praca = ctx.praca
    lab = os.path.join(praca, pakiet.NAZWA_LAB)
    znacznik = os.path.join(praca, ZNACZNIK)
    poprz = hashlib.sha256(json.dumps(_poprzednicy(ctx), sort_keys=True).encode()).hexdigest()
    z = jl(znacznik)
    if z and os.path.isfile(lab):
        if z.get('poprzednicy') != poprz:
            raise BladEtapu('pakiet LAB w %s powstał z innych wyników etapów 2–10, a assemble.py nie może działać drugi raz w tym samym '
                            'katalogu praca; zbuduj od nowa (build --new)' % praca)
        ctx.szczegol('pakiet LAB już złożony, sprawdzam sumę')
        if pakiet.sha_pliku(lab) != z.get('lab_sha256'):
            raise BladEtapu('pakiet LAB %s zmienił się po składaniu; zbuduj od nowa (build --new)' % lab)
        ctx.log('assemble.py już wykonany dla tych wejść: używam %s' % lab)
    else:
        if os.path.exists(lab) or _po_assemble_w_polowie(praca):
            raise BladEtapu('poprzednie assemble.py przerwało się po przeniesieniu plików w %s; tego katalogu nie da się złożyć '
                            'ponownie. Zbuduj od nowa (build --new)' % praca)
        asm = os.path.join(ctx.operator, 'assemble.py')
        if not os.path.isfile(asm):
            raise BladEtapu('brak %s (kod operatora niekompletny)' % asm)
        ctx.szczegol('assemble.py: łączę graf, kafle, rdzeń i dowody')
        ctx.sh([sys.executable, '-B', asm, praca], cwd=praca, env={'PYTHONDONTWRITEBYTECODE': '1'})
        if not os.path.isfile(lab) or os.path.getsize(lab) == 0:
            raise BladEtapu('assemble.py skończył bez błędu, ale nie ma pakietu %s' % lab)
        pakiet.zapisz_json(znacznik, {'poprzednicy': poprz, 'lab_sha256': pakiet.sha_pliku(lab)})
    ctx.szczegol('układ końcowy paczki (bez podpisu)')
    try:
        rap = pakiet.zloz(lab, ctx.paczka, P.get('approval_id'), bool(P.get('integration_only', True)), P.get('extra_dir') or None, log=ctx.log)
    except pakiet.BladPakietu as e:
        raise BladEtapu('składanie paczki: %s' % e)
    mb = os.path.getsize(os.path.join(ctx.paczka, pakiet.NAZWA_PACZKI)) / 1e6
    rap['szczegol'] = 'paczka %d plików, %.0f MB, graf %s' % (rap['files'], mb, (rap.get('graph_generation_id') or '')[:12])
    return rap
