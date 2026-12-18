#!/usr/bin/env python3
"""Atrapa programu `adb` do testów wysyłki na tablet (mapgen/tablet.py). Kopiowana do katalogu tymczasowego jako `adb`
i wstawiana na początek PATH. Zachowanie z pliku $ATRAPA_ADB/konf.json, „karta” tabletu w $ATRAPA_ADB/sdcard,
każde wywołanie dopisywane do $ATRAPA_ADB/wywolania.jsonl (testy sprawdzają, czego mapgen dotykał).

konf.json: {"urzadzenia": [{"serial", "stan", "model"}], "wolne_kb": int, "df": "toybox|stary|brak",
            "push": "ok|przerwij|stoj", "push_wolno_s": float, "push_postep": bool, "sha_zly": bool, "brak_sha256sum": bool}"""
import hashlib
import json
import os
import shlex
import sys
import time

D = os.environ['ATRAPA_ADB']
with open(os.path.join(D, 'konf.json')) as f:
    K = json.load(f)
ROOT = os.path.join(D, 'sdcard')


def zapisz(**kw):
    with open(os.path.join(D, 'wywolania.jsonl'), 'a') as f:
        f.write(json.dumps(kw) + '\n')


def koniec(tekst, kod):
    if tekst:
        sys.stdout.write(tekst if tekst.endswith('\n') else tekst + '\n')
    sys.stdout.flush()
    sys.exit(kod)


def mapuj(p):
    """Ścieżka tabletu -> plik w katalogu testu. Poza /sdcard/Download = naruszenie (zapisane, błąd)."""
    if p != '/sdcard/Download' and not p.startswith('/sdcard/Download/'):
        zapisz(naruszenie=p)
        koniec('atrapa: odmowa, ścieżka poza /sdcard/Download: %s' % p, 1)
    if '..' in p.split('/'):
        zapisz(naruszenie=p)
        koniec('atrapa: odmowa, .. w ścieżce', 1)
    return ROOT + p[len('/sdcard'):]


args = sys.argv[1:]
serial = None
if args[:1] == ['-s']:
    serial, args = args[1], args[2:]
zapisz(serial=serial, args=args)
devs = K.get('urzadzenia', [])
if args[:1] == ['devices']:
    out = '* daemon not running; starting now at tcp:5037\n* daemon started successfully\nList of devices attached\n'
    for u in devs:
        out += '%-22s %s%s\n' % (u['serial'], u['stan'], (' usb:1-1 product:t797 model:%s device:t797 transport_id:3' % u['model'])
                                 if u.get('model') and u['stan'] == 'device' else ' transport_id:4')
    koniec(out + '\n', 0)
if serial is None:
    if len(devs) != 1:
        koniec('adb: more than one device/emulator' if devs else 'adb: no devices/emulators found', 1)
    serial = devs[0]['serial']
u = [x for x in devs if x['serial'] == serial]
if not u:
    koniec("adb: device '%s' not found" % serial, 1)
if u[0]['stan'] != 'device':
    koniec('adb: device %s' % u[0]['stan'], 1)

if args[0] == 'push':
    lokalny, zdalny = args[1], args[2]
    dst = mapuj(zdalny)
    rozm = os.path.getsize(lokalny)
    tryb = K.get('push', 'ok')
    with open(lokalny, 'rb') as fi, open(dst, 'wb') as fo:
        kawalek = max(1, rozm // 10)
        n = 0
        while True:
            b = fi.read(kawalek)
            if not b:
                break
            fo.write(b)
            fo.flush()
            n += len(b)
            if K.get('push_postep'):
                sys.stdout.write('[%3d%%] %s\r' % (100 * n // rozm, zdalny))
                sys.stdout.flush()
            if tryb == 'przerwij' and n >= rozm // 2:
                koniec('adb: error: failed to copy \'%s\' to \'%s\': remote Broken pipe' % (lokalny, zdalny), 1)
            if tryb == 'stoj' and n >= rozm // 2:
                time.sleep(3600)
            time.sleep(K.get('push_wolno_s', 0))
    koniec('%s: 1 file pushed, 0 skipped. 31.2 MB/s (%d bytes in 0.010s)' % (lokalny, rozm), 0)

if args[0] == 'shell':
    t = shlex.split(' '.join(args[1:]))
    toybox = t[:1] == ['toybox']
    if toybox:
        t = t[1:]
    zapisz(shell=t)
    if t[:2] == ['df', '-k']:
        mapuj(t[2])
        if K.get('df') == 'stary':
            koniec('Filesystem               Size     Used     Free   Blksize\n/storage/emulated        25.2G    10.1G    15.1G   4096', 0)
        if K.get('df') == 'brak':
            koniec('df: unknown option -k', 1)
        koniec('Filesystem     1K-blocks     Used Available Use% Mounted on\n/dev/fuse       52564972 12345678 %9d  24%% /storage/emulated'
               % K.get('wolne_kb', 4 << 20), 0)
    if t[:3] == ['stat', '-f', '-c']:
        mapuj(t[4])
        koniec('%d 4096' % (K.get('wolne_kb', 4 << 20) // 4), 0)
    if t[:3] == ['stat', '-c', '%s']:
        p = mapuj(t[3])
        if not os.path.isfile(p):
            koniec("stat: '%s': No such file or directory" % t[3], 1)
        koniec(str(os.path.getsize(p)), 0)
    if t[:1] == ['sha256sum']:
        if K.get('brak_sha256sum') and not toybox:
            koniec('/system/bin/sh: sha256sum: not found', 127)
        p = mapuj(t[1])
        if not os.path.isfile(p):
            koniec('sha256sum: %s: No such file or directory' % t[1], 1)
        h = hashlib.sha256()
        with open(p, 'rb') as f:
            h.update(f.read())
        s = h.hexdigest()
        if K.get('sha_zly'):
            s = ('0' if s[0] != '0' else '1') + s[1:]
        koniec('%s  %s' % (s, t[1]), 0)
    if t[:1] == ['mv'] and len(t) == 3:
        os.replace(mapuj(t[1]), mapuj(t[2]))
        koniec('', 0)
    if t[:2] == ['rm', '-f'] and len(t) == 3:
        p = mapuj(t[2])
        if os.path.exists(p):
            os.remove(p)
        koniec('', 0)
    zapisz(naruszenie='nieznane polecenie: %s' % t)
    koniec('/system/bin/sh: %s: not found' % (t[0] if t else ''), 127)
zapisz(naruszenie='nieznane polecenie adb: %s' % args)
koniec('adb: unknown command %s' % args[0], 1)
