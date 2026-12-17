#!/usr/bin/env python3
"""Read-only validation of a native map candidate; legacy CLI/result preserved.
Optional --require-generations checks the proposed generation contract, not activation.
"""
import argparse
import json
import hashlib
import os
from pathlib import Path
import re
import stat
import zlib

PREFIX_CZESCI = {"c_": "c", "g_": "g", "a_": "a", "n_": "n", "h_": "h"}
MAGICS = {'.ntt': {b'NTT1'}, '.ntg': {b'NTG1'}, '.nta': {b'NTA1', b'NTAI', b'NTAP'}, '.ntn': {b'NTN1'}, '.nth': {b'NTH1'}, '.nto': {b'NTO1'}}
GEN_KEYS = ('graph_generation_id', 'poi_generation_id', 'cartography_generation_id')


def _int(v, low, high):
    return type(v) is int and low <= v <= high


def _open_regular(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    f = os.fdopen(fd, 'rb')
    if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
        f.close()
        raise ValueError('not a regular file')
    return f


def kontrola(kat, caps, require_generations=False, generations=None):
    powody = []
    man = {}
    uzyte_flagi, uzyte_czesci, seen = 0, set(), set()
    root = Path(kat)
    def result():
        return {'ok': not powody, 'powody': powody, 'wersja': man.get('wersja'),
                'built': man.get('built'), 'flagi_uzyte': uzyte_flagi, 'czesci': sorted(uzyte_czesci)}
    try:
        if root.is_symlink() or not root.is_dir():
            raise ValueError('invalid candidate directory')
        with _open_regular(root / 'manifest.json') as f:
            man = json.load(f)
        if not isinstance(man, dict) or not isinstance(caps, dict):
            raise ValueError('manifest/caps not objects')
    except (OSError, ValueError, TypeError) as e:
        man = {}
        powody.append('nieprawidłowy manifest kandydata: %s' % e)
        return result()
    fmt = man.get('format')
    znane = caps.get('flagi_znane')
    if not _int(fmt, 1, 255) or fmt != caps.get('ntt_format'):
        powody.append('niezgodny format mapy')
    if isinstance(znane, str) and znane.isdecimal():
        znane = int(znane)
    if not _int(znane, 0, 255):
        powody.append('nieprawidłowa maska flag urządzenia')
        znane = 0
    dozwolone = set(x.strip() for x in str(caps.get('czesci', '')).split(',') if x.strip())
    if require_generations:
        g = generations if isinstance(generations, dict) else {}
        for k in GEN_KEYS:
            if not isinstance(g.get(k), str) or not re.fullmatch(r'[0-9a-f]{64}', g[k]):
                powody.append('brak/nieprawidłowa generacja: '+k)
        with _open_regular(root / 'manifest.json') as f:
            if g.get('core_manifest_sha256') != hashlib.sha256(f.read()).hexdigest():
                powody.append('generacje nie są przypisane do tego manifestu core')
        for key in ('graph','addr'):
            if not isinstance(man.get(key),dict) or not man[key].get('cells'):
                powody.append('brak obowiązkowej sekcji '+key)
    sections = [('files', man, 'files')]
    for key in ('graph', 'addr', 'znaki', 'wys', 'siec', 'lod1', 'lod2', 'lod3', 'lod4'):
        if key in man:
            section = man[key]
            if not isinstance(section, dict):
                powody.append('nieprawidłowa sekcja '+key)
                continue
            sections.append((key, section, 'cells'))
    for label, section, field in sections:
        entries = section.get(field)
        sfmt = section.get('format')
        if not _int(sfmt, 1, 255):
            powody.append('nieprawidłowy format sekcji '+label)
        if not isinstance(entries, list) or (label == 'files' and not entries):
            powody.append('brak/nieprawidłowa lista plików: '+label)
            continue
        if label == 'files' and not any(isinstance(x,list) and len(x)==3 and isinstance(x[0],str) and re.fullmatch(r'c_-?\d+_-?\d+\.ntt',x[0]) for x in entries):
            powody.append('brak podstawowego kwadratu c_*.ntt')
        total = 0
        for entry in entries:
            if not isinstance(entry, list) or len(entry) != 3:
                powody.append('nieprawidłowy wpis pliku: '+label)
                continue
            name, size, crc = entry
            if (not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_-]+\.[A-Za-z0-9]+', name)
                    or name in seen or not _int(size, 1, 2**63-1) or not _int(crc, 0, 0xffffffff)):
                powody.append('nieprawidłowy lub powtórzony wpis: '+label)
                continue
            seen.add(name)
            total += size
            ext = Path(name).suffix
            expected_ext = {'files':'.ntt','graph':'.ntg','addr':'.nta','znaki':'.ntn','wys':'.nth','siec':'.nto'}.get(label,'.ntt')
            if ext != expected_ext:
                powody.append('niezgodny typ pliku: '+name)
            for pre, c in PREFIX_CZESCI.items():
                if name.startswith(pre):
                    uzyte_czesci.add(c)
            try:
                with _open_regular(root / name) as f:
                    before = os.fstat(f.fileno())
                    header = f.read(32)
                    actual, count = zlib.crc32(header), len(header)
                    while True:
                        chunk = f.read(1024*1024)
                        if not chunk:
                            break
                        actual = zlib.crc32(chunk, actual)
                        count += len(chunk)
                    after = os.fstat(f.fileno())
                    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                        raise ValueError('plik zmieniony podczas kontroli')
                if count != size or actual != crc:
                    powody.append('zły rozmiar lub CRC: '+name)
                magic = header[:4]
                minimum = {b'NTT1':26,b'NTG1':26,b'NTA1':14,b'NTAI':10,b'NTAP':10,b'NTN1':26,b'NTH1':18,b'NTO1':24}.get(magic,32)
                expected_magic = ({b'NTAI'} if name=='a_index.nta' else {b'NTAP'} if name=='a_poi.nta' else {b'NTA1'} if ext=='.nta' else MAGICS.get(ext,set()))
                if count < minimum or magic not in expected_magic or header[4] != sfmt:
                    powody.append('zły nagłówek lub format: '+name)
                elif ext == '.ntt':
                    uzyte_flagi |= header[5]
            except (OSError, ValueError) as e:
                powody.append('nie można sprawdzić pliku %s: %s' % (name, e))
        if 'bytes' in section and (not _int(section['bytes'], 0, 2**63-1) or section['bytes'] != total):
            powody.append('niezgodna suma bajtów: '+label)
    for section, c in (('graph', 'g'), ('addr', 'a')):
        if man.get(section):
            uzyte_czesci.add(c)
    if require_generations:
        # Bind every declared core file, not just the manifest. Legacy path unchanged.
        try:
            evidence = generations.get('files')
            if not isinstance(evidence, dict):
                raise ValueError('brak inwentarza SHA-256')
            expected = {'core/manifest.json'} | {'core/' + n for n in seen}
            if {n for n in evidence if n.startswith('core/')} != expected:
                raise ValueError('niezgodny inwentarz core')
            if {p.name for p in root.iterdir()} != {'manifest.json'} | seen:
                raise ValueError('niezadeklarowane lub brakujące pliki core')
            for name in sorted(expected):
                entry = evidence[name]
                with _open_regular(root / name[5:]) as f:
                    before = os.fstat(f.fileno())
                    h = hashlib.sha256()
                    count = 0
                    for chunk in iter(lambda: f.read(1024*1024), b''):
                        h.update(chunk); count += len(chunk)
                    after = os.fstat(f.fileno())
                    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                        raise ValueError('plik zmieniony podczas kontroli: ' + name)
                if entry != {'bytes': count, 'sha256': h.hexdigest()}:
                    raise ValueError('niezgodny SHA-256 lub rozmiar: ' + name)
        except (AttributeError, TypeError, KeyError, OSError, ValueError) as e:
            powody.append('ścisła kontrola inwentarza: ' + str(e))
    if uzyte_flagi & ~znane:
        powody.append('mapa używa flag 0x%02x, ekran zna 0x%02x' % (uzyte_flagi, znane))
    if uzyte_czesci - dozwolone:
        powody.append('części nieznane ekranowi: '+','.join(sorted(uzyte_czesci-dozwolone)))
    return result()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('kat'); p.add_argument('caps'); p.add_argument('--json'); p.add_argument('--generations'); p.add_argument('--require-generations', action='store_true')
    a = p.parse_args()
    try:
        generations = None
        if a.generations:
            with _open_regular(a.generations) as g:
                generations = json.load(g)
        with _open_regular(a.caps) as f:
            w = kontrola(a.kat, json.load(f), a.require_generations, generations)
    except (OSError, ValueError) as e:
        w = {'ok': False, 'powody': ['nieprawidłowe capabilities: '+str(e)]}
    if a.json:
        with open(a.json, 'w', encoding='utf-8') as f:
            json.dump(w, f, ensure_ascii=False)
    print(json.dumps(w, ensure_ascii=False))
    return 0 if w['ok'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
