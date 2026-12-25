"""Wspólne narzędzia etapów danych mapgen 2 (etapy 2–10, KONTRAKT.md p. 4–5). Tylko biblioteka standardowa, Python 3.9.

Zasady (17.12.2026):
- etap pisze wyłącznie w ctx.praca (układ dawnego „ws”) i w BASE/zasoby (pamięć podręczna); usuwa tylko w ctx.praca
  i pliki/katalogi *.part w BASE/zasoby (funkcje usun() i usun_part() tego pilnują),
- każdy etap na starcie sprząta WŁASNE częściowe wyniki, więc po błędzie albo STOP da się go uruchomić ponownie,
- długie polecenia idą przez ctx.sh (jeden dziennik, STOP), na Macu z przedrostkiem `caffeinate -i`,
- katalog bin/ w ctx.praca składany jest z mapgen/operator (kod operatora R4–R4.3) i bin-pomocnicze/ (pliki silnik-tras
  przypięte sumą blob git), dokładnie w kolejności dawnego BUILD-CT100.sh (wiersze ok. 108–135).
"""
import hashlib
import http.client
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid

TU = os.path.dirname(os.path.abspath(__file__))
KOD_MAPGEN = os.path.dirname(TU)

# Zmienne profilu mapy (dawne MAC-MAP.sh, ustawiane dla WSZYSTKICH etapów: przy wznowieniu rdzeń i a_poi.nta szły
# z surowego OSM, gdy MAPA_POI_SNAPSHOT był tylko w etapie kafli – „Maldor/Bliska”, 17.12).
PROFIL_MAPY = {
    "APEX_MAP_BETA": "1", "MAPA_APEX_BUDYNKI": "pelne", "MAPA_APEX_PRZEGLAD": "1", "MAPA_APEX_TLO_EUROPA": "1",
    "MAPA_APEX_TUNELE": "1", "MAPA_APEX_LIMITY": "1", "MAPA_APEX_PASY": "1", "MAPA_APEX_GRUNTOWE": "1",
    "MAPA_APEX_PROMY": "1", "MAPA_APEX_ZNAKI_STOP": "1", "MAPA_APEX_PRZEJAZDY_KOLEJOWE": "1", "MAPA_APEX_BRODY": "1",
    "MAPA_APEX_SZCZYTY": "1", "MAPA_APEX_ZRODLA": "1", "MAPA_APEX_POI_DODATKOWE": "postoj,uslugi,kemping",
    "MAPA_APEX_BARY": "1", "MAPA_APEX_SZLABANY": "1", "MAPA_POI_BEZ": "",
    # 25.12: tło Europy (z0–z8) jak w poprzedniej mapie; bez niego po oddaleniu poza Polską było pusto (zoom 8: 69 kafli zamiast 300).
    # 24.12 (Adrian 23.12: „drzew to ostatnio w ogóle nie widziałem”): mapgen 2 nie robił warstwy tree, choć aplikacja ma przełącznik
    # „Drzewa na mapie”. Drzewa i szpalery z OSM + drzewa rozsypane w lasach (budżet: DRZEWA_LAS_MB, w params.json „drzewa_las_mb”).
    "MAPA_APEX_DRZEWA": "1", "MAPA_APEX_SZPALERY": "1",
}
DRZEWA_LAS_MB = 150     # przy ok. 93 tys. km² lasów to drzewo co ok. 53 m; 0 = bez drzew w lasach
# Pamięć podręczna SQLite dla kompilatora i emisji grafu na Macu (dawne MAC-IR.sh / MAC-EMIT.sh).
SQLITE_CACHE_MIB = 12288
APEX_PARALEL = 4
GLIFY = (("Noto Sans Regular", "Noto Sans Bold"), ("0-255", "256-511", "8192-8447"))
UA = "mapgen/2 (budowa mapy offline)"


# ---------------------------------------------------------------- błąd etapu
class _BladEtapuZapas(Exception):
    """Używany tylko, gdy silnik (mapgen/silnik.py) nie jest wczytany, np. w testach."""


def _klasa_bledu():
    for nazwa in ("silnik", "mapgen.silnik", "__main__"):
        m = sys.modules.get(nazwa)
        if m is not None and isinstance(getattr(m, "BladEtapu", None), type):
            return m.BladEtapu
    try:
        from silnik import BladEtapu as B  # noqa: WPS433 - silnik leży katalog wyżej
        return B
    except Exception:  # noqa: BLE001 - brak silnika (testy) albo import cykliczny
        return _BladEtapuZapas


def blad(tekst):
    """Wyjątek BladEtapu silnika (albo zapasowy). Użycie: raise blad('co się stało i co zrobić')."""
    return _klasa_bledu()(tekst)


def czy_blad_etapu(e):
    return isinstance(e, (_klasa_bledu(), _BladEtapuZapas))


# ---------------------------------------------------------------- ścieżki i pliki
def p(ctx, *czesci):
    return os.path.join(os.fspath(ctx.praca), *czesci)


def operator(ctx):
    o = getattr(ctx, "operator", None)
    return os.fspath(o) if o else os.path.join(KOD_MAPGEN, "operator")


def zasoby(ctx, *czesci):
    return os.path.join(os.fspath(ctx.zasoby), *czesci)


def params(ctx):
    return dict(getattr(ctx, "params", None) or {})


def _wewnatrz(sciezka, katalog):
    s = os.path.realpath(sciezka)
    k = os.path.realpath(katalog)
    return s != k and s.startswith(k.rstrip(os.sep) + os.sep)


def usun(ctx, *sciezki):
    """Usuwa pliki/katalogi WYŁĄCZNIE wewnątrz ctx.praca (dowiązanie usuwa samo dowiązanie, nie cel)."""
    pr = os.path.realpath(os.fspath(ctx.praca))
    for s in sciezki:
        s = os.fspath(s)
        if not os.path.lexists(s):
            continue
        if os.path.islink(s):
            gdzie = os.path.join(os.path.realpath(os.path.dirname(os.path.abspath(s))), os.path.basename(s))
        else:
            gdzie = os.path.realpath(s)
        if not gdzie.startswith(pr + os.sep):
            raise blad("odmowa usunięcia poza katalogiem roboczym budowy: %s" % s)
        if os.path.islink(s) or not os.path.isdir(s):
            os.unlink(s)
        else:
            shutil.rmtree(s)


def usun_part(ctx, s):
    """Usuwa tylko niedokończone pobranie *.part (plik albo katalog) w BASE/zasoby."""
    s = os.fspath(s)
    if not os.path.lexists(s):
        return
    if not (s.endswith(".part") or s.endswith(".part.json")) or not _wewnatrz(s, ctx.zasoby):
        raise blad("odmowa usunięcia: %s (w zasobach wolno usuwać tylko *.part)" % s)
    if os.path.isdir(s) and not os.path.islink(s):
        shutil.rmtree(s)
    else:
        os.unlink(s)


def sha256_pliku(sciezka, blok=1 << 22):
    h = hashlib.sha256()
    with open(sciezka, "rb") as f:
        for b in iter(lambda: f.read(blok), b""):
            h.update(b)
    return h.hexdigest()


def md5_i_sha256(sciezka, blok=1 << 22):
    m, s = hashlib.md5(), hashlib.sha256()  # noqa: S324 - md5 tylko do porównania z plikiem .md5 Geofabrik
    with open(sciezka, "rb") as f:
        for b in iter(lambda: f.read(blok), b""):
            m.update(b)
            s.update(b)
    return m.hexdigest(), s.hexdigest()


def git_blob_sha1(dane):
    return hashlib.sha1(b"blob " + str(len(dane)).encode() + b"\0" + dane).hexdigest()  # noqa: S324 - tożsamość git


def kanon(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha_kanon(x):
    return hashlib.sha256(kanon(x).encode("utf-8")).hexdigest()


def czytaj_json(sciezka, domyslnie=None):
    try:
        with open(sciezka, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        if domyslnie is not None:
            return domyslnie
        raise


def zapisz_json(sciezka, obj, wciecie=2, sortuj=False):
    os.makedirs(os.path.dirname(os.path.abspath(sciezka)), exist_ok=True)
    tmp = "%s.tmp-%d" % (sciezka, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=wciecie, sort_keys=sortuj)
        f.write("\n")
    os.replace(tmp, sciezka)


def suma(ctx, sciezka):
    """SHA-256 pliku z pamięcią (rozmiar + mtime_ns) w praca/scratch/.sumy.json: wejscia() nie liczy 2 GB przy każdym wywołaniu."""
    sciezka = os.path.abspath(os.fspath(sciezka))
    try:
        st = os.stat(sciezka)
    except OSError:
        return "brak"
    pam = p(ctx, "scratch", ".sumy.json")
    d = czytaj_json(pam, {})
    k = "%s|%d|%d" % (sciezka, st.st_size, st.st_mtime_ns)
    if k not in d:
        d = {x: v for x, v in d.items() if not x.startswith(sciezka + "|")}
        d[k] = sha256_pliku(sciezka)
        try:
            zapisz_json(pam, d, wciecie=None)
        except OSError:
            pass
    return d[k]


def sumy_drzewa(katalog, pliki=None):
    """{ścieżka względna: sha256} dla wszystkich (albo wybranych) plików drzewa, bez __pycache__."""
    out = {}
    for root, dirs, files in os.walk(katalog):
        dirs[:] = sorted(x for x in dirs if x != "__pycache__")
        for n in sorted(files):
            if n.endswith(".pyc"):
                continue
            pe = os.path.join(root, n)
            rel = os.path.relpath(pe, katalog).replace(os.sep, "/")
            if pliki is None or rel in pliki:
                out[rel] = sha256_pliku(pe)
    return out


def klonuj(src, dst):
    """Kopia pliku/katalogu; na macOS najpierw klon APFS (`cp -c`), przy niepowodzeniu zwykła kopia."""
    src, dst = os.fspath(src), os.fspath(dst)
    if os.path.lexists(dst):
        raise blad("cel kopii już istnieje: %s" % dst)
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    if platform.system() == "Darwin":
        r = subprocess.run(["cp", "-cR" if os.path.isdir(src) else "-c", src, dst], capture_output=True)
        if r.returncode == 0:
            return "klon"
        if os.path.isdir(dst):
            shutil.rmtree(dst)
        elif os.path.lexists(dst):
            os.unlink(dst)
    if os.path.isdir(src):
        shutil.copytree(src, dst, symlinks=False)
    else:
        shutil.copy2(src, dst)
    return "kopia"


def czy_stop(ctx):
    """STOP w pętli w Pythonie: ctx.sprawdz_stop() silnika (wyjątek Zatrzymano, budowa „zatrzymana”), inaczej plik STOP."""
    spr = getattr(ctx, "sprawdz_stop", None)
    if callable(spr):
        spr()
    b = getattr(ctx, "budowa", None)
    return bool(b) and os.path.exists(os.path.join(os.fspath(b), "STOP"))


def gb(n):
    return ("%.1f GB" % (n / 1e9)).replace(".", ",")


def rozmiar_drzewa(katalog, wzorzec=None):
    n = 0
    for root, _, files in os.walk(katalog):
        for f in files:
            if wzorzec and not re.search(wzorzec, f):
                continue
            try:
                n += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return n


# ---------------------------------------------------------------- przebiegi (tożsamość wyników etapów)
def zapisz_przebieg(ctx, klucz, **dane):
    """Na KOŃCU udanego etapu: losowy identyfikator przebiegu. Etapy zależne wpisują go do wejscia(), więc ponowne
    wykonanie etapu (np. nowy offline-map/) wymusza ponowne wykonanie zależnych, zamiast pominąć je z brakującym wynikiem."""
    d = {"id": uuid.uuid4().hex, "czas": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    d.update(dane)
    zapisz_json(p(ctx, "przebiegi", klucz + ".json"), d)
    return d["id"]


def przebieg(ctx, klucz):
    return czytaj_json(p(ctx, "przebiegi", klucz + ".json"), {}).get("id", "brak")


def usun_przebieg(ctx, klucz):
    usun(ctx, p(ctx, "przebiegi", klucz + ".json"))


def tozsamosc_kodu(ctx, *wzgledne):
    """Suma wybranych plików/katalogów mapgen/operator + tego modułu (silnik dodaje sumę samego modułu etapu)."""
    op = operator(ctx)
    d = {"_wspolne.py": sha256_pliku(os.path.abspath(__file__))}
    for w in wzgledne:
        pe = os.path.join(op, w)
        if os.path.isdir(pe):
            d[w] = sha_kanon(sumy_drzewa(pe))
        elif os.path.isfile(pe):
            d[w] = sha256_pliku(pe)
        else:
            d[w] = "brak"
    return sha_kanon(d)


def wejscia_wspolne(ctx, zalezy_od=(), kod=(), **inne):
    w = {"kod": tozsamosc_kodu(ctx, *kod)}
    for k in zalezy_od:
        w["przebieg_" + k] = przebieg(ctx, k)
    bi = p(ctx, "build-inputs.json")
    if "osm" in zalezy_od:
        # bez overture_release: to pole dopisuje etap „overture” (jego wynik niesie przebieg_overture), więc sam etap
        # overture po wykonaniu nie zmienia własnej tożsamości
        d = czytaj_json(bi, {}) if os.path.isfile(bi) else {}
        d.pop("overture_release", None)
        w["build-inputs.json"] = sha_kanon(d) if d else "brak"
    for k, v in inne.items():
        w[k] = v if isinstance(v, str) else kanon(v)
    return w


# ---------------------------------------------------------------- piny operatora
def piny(ctx):
    return czytaj_json(os.path.join(operator(ctx), "graph", "PINS.json"))


def piny_pomocnicze(ctx):
    return czytaj_json(os.path.join(operator(ctx), "bin-pomocnicze", "PINY.json"))


def spec(ctx):
    pe = p(ctx, "build-inputs.json")
    if not os.path.isfile(pe):
        raise blad("brak build-inputs.json w katalogu roboczym: najpierw etap „osm”")
    return czytaj_json(pe)


def pbf(ctx):
    s = spec(ctx)
    pe = s["pbf_path"]
    if not os.path.isfile(pe):
        raise blad("brak pliku PBF %s (zasoby/osm); uruchom ponownie etap „osm”" % pe)
    if os.path.getsize(pe) != s["poland"]["bytes"]:
        raise blad("PBF %s ma inny rozmiar niż w build-inputs.json; uruchom ponownie etap „osm”" % pe)
    return pe


def bbox_tekst(s):
    return ",".join(str(x) for x in s["overture_bbox"])


def sprawdz_okno_czasu(s, pins):
    """Okno czasu grafu i TZIF są zamrożone (PINS.json: „separate contract renewal required”). Graf liczony z danych
    spoza okna byłby po cichu błędny, więc stop z jasnym komunikatem."""
    import datetime as dt
    start, koniec = pins["coverage"]
    d = dt.datetime.strptime(s["snapshot_date"], "%Y-%m-%d").replace(tzinfo=dt.timezone.utc)
    t = int(d.timestamp())
    od = dt.datetime.fromtimestamp(start, dt.timezone.utc).strftime("%Y-%m-%d")
    do = dt.datetime.fromtimestamp(koniec, dt.timezone.utc).strftime("%Y-%m-%d")
    if not (start <= t < koniec):
        raise blad("dane OSM z %s są poza zamrożonym oknem czasu grafu %s – %s (PINS.json: coverage i TZIF). Grafu nie liczę. "
                   "Potrzebne odnowienie kontraktu okna czasu (nowe coverage + TZIF w operatorze), decyzja Adriana."
                   % (s["snapshot_date"], od, do))
    return {"od": od, "do": do, "dni_do_konca": (koniec - t) // 86400}


def wczytaj_build_inputs_operatora(ctx):
    """Moduł mapgen/operator/build_inputs.py (read_spec operatora) wczytany bez zapisu bajtkodu w katalogu kodu."""
    import importlib.util
    sys.dont_write_bytecode, stare = True, sys.dont_write_bytecode
    try:
        spec_ = importlib.util.spec_from_file_location("mapgen_operator_build_inputs", os.path.join(operator(ctx), "build_inputs.py"))
        m = importlib.util.module_from_spec(spec_)
        spec_.loader.exec_module(m)
    finally:
        sys.dont_write_bytecode = stare
    return m


def read_spec_operatora(ctx, sciezka):
    """Pełna kontrola operatora (ta sama, którą wywołuje emit_disk.py), z APEX_PBF_ROOT = BASE/zasoby/osm."""
    m = wczytaj_build_inputs_operatora(ctx)
    stare = os.environ.get("APEX_PBF_ROOT")
    os.environ["APEX_PBF_ROOT"] = os.path.abspath(zasoby(ctx, "osm"))
    try:
        return m.read_spec(sciezka)
    except (ValueError, KeyError, TypeError) as e:
        raise blad("build-inputs.json nie przechodzi kontroli operatora (build_inputs.read_spec): %s" % e)
    finally:
        if stare is None:
            os.environ.pop("APEX_PBF_ROOT", None)
        else:
            os.environ["APEX_PBF_ROOT"] = stare


# ---------------------------------------------------------------- środowisko i uruchamianie
def ktory(nazwa, bez=None):
    sciezka = os.environ.get("PATH", "")
    if bez:
        b = os.path.realpath(bez)
        sciezka = os.pathsep.join(x for x in sciezka.split(os.pathsep) if x and os.path.realpath(x) != b)
    return shutil.which(nazwa, path=sciezka)


def srodowisko(ctx, **dodatkowe):
    """Środowisko wszystkich narzędzi (dawne MAC-MAP.sh + BUILD-CT100.sh): bin/ na początku PATH (osmium = osmium-disk-wrapper),
    snapshot POI i profil mapy dla WSZYSTKICH etapów, scratch w katalogu budowy, bez bajtkodu w katalogu kodu."""
    e = dict(os.environ)
    for k in ("PYTHONPATH", "PYTHONHOME"):
        e.pop(k, None)
    binp = p(ctx, "bin")
    scratch = p(ctx, "scratch")
    os.makedirs(scratch, exist_ok=True)
    os.makedirs(p(ctx, "evidence"), exist_ok=True)
    real = e.get("APEX_OSMIUM_REAL")
    if not real or os.path.realpath(os.path.dirname(real)) == os.path.realpath(binp):
        real = ktory("osmium", bez=binp)
    if real:
        e["APEX_OSMIUM_REAL"] = real
    else:
        e.pop("APEX_OSMIUM_REAL", None)
    e["PATH"] = binp + os.pathsep + os.pathsep.join(x for x in e.get("PATH", "").split(os.pathsep)
                                                     if x and os.path.realpath(x) != os.path.realpath(binp))
    loc = "en_US.UTF-8" if platform.system() == "Darwin" else "C.UTF-8"
    e.update({
        "APEX_GRAPH2_NONROUTING": "1", "TMPDIR": scratch, "SQLITE_TMPDIR": scratch, "APEX_EVIDENCE_DIR": p(ctx, "evidence"),
        "PYTHONDONTWRITEBYTECODE": "1", "LANG": loc, "LC_ALL": loc,
        "APEX_BUILD_SPEC": p(ctx, "build-inputs.json"), "APEX_PBF_ROOT": os.path.abspath(zasoby(ctx, "osm")),
        "APEX_PRG_LINES": p(ctx, "scratch", "prg.geojsonseq"), "MAPA_POI_SNAPSHOT": p(ctx, "poi-snapshot.json"),
        "MAPA_APEX_DRZEWA_LAS_MB": str(drzewa_las_mb(ctx)),
        "APEX_PARALEL": str(params(ctx).get("apex_paralel", APEX_PARALEL)),
    })
    e.update(PROFIL_MAPY)
    e.update({k: str(v) for k, v in dodatkowe.items()})
    return e


def wymagaj(narzedzie, env=None):
    brak = not shutil.which(narzedzie, path=(env or os.environ).get("PATH"))
    if narzedzie == "osmium" and env is not None and not env.get("APEX_OSMIUM_REAL"):
        brak = True     # w PATH jest tylko bin/osmium (osmium-disk-wrapper), a prawdziwego osmium, które on woła, nie ma
    if brak:
        raise blad("brak narzędzia %s (Homebrew: brew install %s)" % (narzedzie, {"osmium": "osmium-tool", "tile-join": "tippecanoe"}.get(narzedzie, narzedzie)))


def drzewa_las_mb(ctx):
    v = params(ctx).get("drzewa_las_mb", DRZEWA_LAS_MB)
    if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 1000:
        raise blad("params.json: drzewa_las_mb ma być liczbą całkowitą 0–1000 (MB), jest %r" % (v,))
    return v


def dlugie(cmd):
    """Długie polecenie: na Macu `caffeinate -i` (Mac nie zasypia w trakcie), gdzie indziej bez zmian."""
    c = shutil.which("caffeinate")
    return [c, "-i"] + list(cmd) if c else list(cmd)


def sh(ctx, cmd, env=None, cwd=None, dlugo=False):
    cmd = [os.fspath(x) for x in cmd]
    return ctx.sh(dlugie(cmd) if dlugo else cmd, env=env, cwd=cwd)


def py():
    return sys.executable or "python3"


class Monitor:
    """Wątek: co `co` sekund ctx.szczegol(fn()) – tani podgląd postępu (rozmiar bazy, katalogu)."""

    def __init__(self, ctx, fn, co=60):
        self.ctx, self.fn, self.co = ctx, fn, co
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._petla, daemon=True)

    def _petla(self):
        while not self._stop.wait(self.co):
            try:
                t = self.fn()
                if t:
                    self.ctx.szczegol(t)
            except BaseException:  # noqa: BLE001 - podgląd (osobny wątek) nie może przerwać etapu
                pass

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *a):
        self._stop.set()
        self._t.join(timeout=5)
        return False


# ---------------------------------------------------------------- bin/ i glify
def _klucz_bin(ctx):
    op = operator(ctx)
    zrodla = {}
    for k in ("legacy", "bin-pomocnicze"):
        for rel, h in sumy_drzewa(os.path.join(op, k)).items():
            zrodla[k + "/" + rel] = h
    for rel in ("legacy-durable/build_map.py", "legacy-durable/cellstore.py", "legacy-durable/poi_engine.py",
                "legacy-durable/osmium-disk-wrapper", "patch_prep_vector.py", "patch_prep_vector_snapshot.py", "patch_prep_vector_znaki.py"):
        zrodla[rel] = sha256_pliku(os.path.join(op, rel))
    zrodla["python"] = sys.version.split()[0]
    return sha_kanon(zrodla)


def _bin_aktualny(binp, klucz):
    m = czytaj_json(os.path.join(binp, ".mapgen-bin.json"), {})
    if m.get("klucz") != klucz:
        return False
    try:
        return sumy_drzewa(binp, set(m["pliki"])) == m["pliki"] and set(os.listdir(binp)) == set(m["pliki"]) | {".mapgen-bin.json"}
    except (OSError, KeyError):
        return False


def przygotuj_bin(ctx):
    """praca/bin jak w BUILD-CT100.sh: 7 pomocników silnik-tras (sprawdzone sumą blob git z PINY.json) → patch_prep_vector.py
    (R4: parkingi znaczące) → patch_prep_vector_snapshot.py (17.12: POI w kaflach wg poi-snapshot)
    → patch_prep_vector_znaki.py (24.12: podwójny STOP, numery tras E) → legacy/ → legacy-durable
    (build_map, cellstore, poi_engine z poprawką R4.3) → osmium-disk-wrapper jako bin/osmium. Idempotentne (znacznik z sumami)."""
    op = operator(ctx)
    binp = p(ctx, "bin")
    klucz = _klucz_bin(ctx)
    if _bin_aktualny(binp, klucz):
        return binp
    tmp = p(ctx, "bin.part")
    usun(ctx, binp, tmp)
    os.makedirs(tmp)
    pp = piny_pomocnicze(ctx)
    pom = os.path.join(op, "bin-pomocnicze")
    obecne = {n for n in os.listdir(pom) if n.endswith(".py")}
    if obecne != set(pp["helper_git_blob_sha1"]):
        raise blad("bin-pomocnicze: inny zestaw plików niż w PINY.json: %s" % sorted(obecne ^ set(pp["helper_git_blob_sha1"])))
    for n, h in sorted(pp["helper_git_blob_sha1"].items()):
        with open(os.path.join(pom, n), "rb") as f:
            b = f.read()
        if git_blob_sha1(b) != h:
            raise blad("pomocnik %s różni się od przypiętej wersji (blob %s, jest %s); kod mapgen/operator jest niespójny"
                       % (n, h, git_blob_sha1(b)))
        with open(os.path.join(tmp, n), "wb") as f:
            f.write(b)
    av = os.path.join(tmp, "apex-prep-vector.py")
    for latka, znak in (("patch_prep_vector.py", "parking_znaczacy"), ("patch_prep_vector_snapshot.py", "APEX_POI_SNAPSHOT"),
                        ("patch_prep_vector_znaki.py", "scal_znaki")):
        r = subprocess.run([py(), "-B", os.path.join(op, latka), av], capture_output=True, text=True)
        with open(av, encoding="utf-8") as f:
            if r.returncode != 0 or znak not in f.read():
                raise blad("łatka %s nie weszła w apex-prep-vector.py: %s" % (latka, (r.stderr or r.stdout).strip()[-300:]))
    if os.path.exists(av + ".bak"):
        os.unlink(av + ".bak")
    leg = os.path.join(op, "legacy")
    for n in sorted(os.listdir(leg)):
        if n == "__pycache__":
            continue
        s = os.path.join(leg, n)
        if os.path.isdir(s):
            shutil.copytree(s, os.path.join(tmp, n), dirs_exist_ok=True)
        else:
            shutil.copy2(s, os.path.join(tmp, n))
    for n in ("build_map.py", "cellstore.py", "poi_engine.py"):
        shutil.copy2(os.path.join(op, "legacy-durable", n), os.path.join(tmp, n))
    shutil.copy2(os.path.join(op, "legacy-durable", "osmium-disk-wrapper"), os.path.join(tmp, "osmium"))
    os.chmod(os.path.join(tmp, "osmium"), 0o700)
    for n in os.listdir(tmp):
        if n.endswith(".sh"):
            os.chmod(os.path.join(tmp, n), 0o755)
    pliki = sumy_drzewa(tmp)
    zapisz_json(os.path.join(tmp, ".mapgen-bin.json"), {"klucz": klucz, "pliki": pliki, "pomocnicy_commit": pp.get("helper_commit")})
    os.replace(tmp, binp)
    os.makedirs(p(ctx, "evidence"), exist_ok=True)
    with open(p(ctx, "evidence", "cartography-code.sha256"), "w") as f:
        f.write("".join("%s  %s\n" % (h, n) for n, h in sorted(pliki.items())))
    ctx.log("bin/: %d plików z mapgen/operator, pomocnicy zgodni z blob git (commit %s)" % (len(pliki), pp.get("helper_commit", "?")[:12]))
    return binp


def przygotuj_glify(ctx):
    """praca/glyphs: tylko 2 kroje × 3 zakresy (jak w BUILD-CT100.sh) z BASE/zasoby/glyphs; katalog trafia do offline-map/glyphs."""
    g = p(ctx, "glyphs")
    usun(ctx, g)
    for font in GLIFY[0]:
        os.makedirs(os.path.join(g, font))
        for rng in GLIFY[1]:
            s = zasoby(ctx, "glyphs", font, rng + ".pbf")
            if not os.path.isfile(s) or os.path.getsize(s) == 0:
                raise blad("brak glifu %s/%s.pbf w %s (zasoby, etap kontrola_wstepna)" % (font, rng, zasoby(ctx, "glyphs")))
            shutil.copyfile(s, os.path.join(g, font, rng + ".pbf"))
    return g


def sumy_glifow(ctx):
    d = {}
    for font in GLIFY[0]:
        for rng in GLIFY[1]:
            s = zasoby(ctx, "glyphs", font, rng + ".pbf")
            d[font + "/" + rng] = sha256_pliku(s) if os.path.isfile(s) else "brak"
    return sha_kanon(d)


# ---------------------------------------------------------------- pobieranie z wznawianiem
class BladPobierania(Exception):
    pass


def pobierz_tekst(url, proby=5, przerwa=5.0, timeout=60, log=print, spij=time.sleep):
    ost = None
    for n in range(1, proby + 1):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            ost = e
            if e.code not in (408, 425, 429, 500, 502, 503, 504):
                raise BladPobierania("HTTP %d: %s" % (e.code, url))
        except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
            ost = e
        log("pobieranie %s: próba %d/%d nieudana (%s)" % (url, n, proby, ost))
        if n < proby:
            spij(min(120.0, przerwa * 2 ** (n - 1)))
    raise BladPobierania("nie pobrano %s po %d próbach: %s" % (url, proby, ost))


def pobierz_plik(url, cel, proby=6, przerwa=5.0, timeout=60, md5=None, log=print, postep=None, stop=None, spij=time.sleep):
    """Pobiera url do `cel` przez `cel`.part: wznawianie (HTTP Range + If-Range z ETag/Last-Modified, inaczej od zera),
    ponawianie z narastającą przerwą, kontrola Content-Length i md5. Zwraca {"md5", "sha256", "bytes", "wznowiono"}.
    Plik zmieniony na serwerze w trakcie (If-Range nie pasuje → 200) pobierany jest od początku."""
    part, meta = cel + ".part", cel + ".part.json"
    wznowiono = False
    ost = None
    for n in range(1, proby + 1):
        if stop and stop():
            raise BladPobierania("zatrzymano (STOP)")
        try:
            m = czytaj_json(meta, {}) if os.path.exists(meta) else {}
            mam = os.path.getsize(part) if os.path.exists(part) else 0
            naglowki = {"User-Agent": UA}
            if mam and m.get("url") == url and m.get("walidator"):
                naglowki["Range"] = "bytes=%d-" % mam
                naglowki["If-Range"] = m["walidator"]
            elif mam:
                mam = 0
            try:
                r = urllib.request.urlopen(urllib.request.Request(url, headers=naglowki), timeout=timeout)
            except urllib.error.HTTPError as e:
                if e.code == 416 and mam:
                    cr = e.headers.get("Content-Range", "")
                    if cr.startswith("bytes */") and cr[8:].isdigit() and int(cr[8:]) == mam:
                        break   # już całe
                    mam = 0
                    if os.path.exists(part):
                        os.unlink(part)
                    raise BladPobierania("HTTP 416, pobieram od początku")
                raise
            with r:
                dlug = r.headers.get("Content-Length")
                if r.status == 206:
                    cr = r.headers.get("Content-Range", "")
                    mt = re.match(r"bytes (\d+)-(\d+)/(\d+|\*)", cr)
                    if not mt or int(mt.group(1)) != mam:
                        raise BladPobierania("zły Content-Range: %r" % cr)
                    calosc = int(mt.group(3)) if mt.group(3) != "*" else None
                    tryb = "ab"
                    wznowiono = True
                    log("pobieranie: wznawiam od %d B" % mam)
                elif r.status == 200:
                    calosc = int(dlug) if dlug and dlug.isdigit() else None
                    tryb, mam = "wb", 0
                else:
                    raise BladPobierania("HTTP %d" % r.status)
                walidator = r.headers.get("ETag") or r.headers.get("Last-Modified") or ""
                zapisz_json(meta, {"url": url, "walidator": walidator, "calosc": calosc}, wciecie=None)
                t0 = time.time()
                with open(part, tryb) as f:
                    while True:
                        if stop and stop():
                            raise BladPobierania("zatrzymano (STOP)")
                        b = r.read(1 << 20)
                        if not b:
                            break
                        f.write(b)
                        mam += len(b)
                        if postep and time.time() - t0 > 5:
                            t0 = time.time()
                            postep(mam, calosc)
                if calosc is not None and mam != calosc:
                    raise BladPobierania("przerwane: %d z %d B" % (mam, calosc))
            break
        except (urllib.error.URLError, OSError, http.client.HTTPException, socket.timeout, BladPobierania) as e:
            if "zatrzymano" in str(e):
                raise
            if isinstance(e, urllib.error.HTTPError) and e.code in (401, 403, 404, 410):
                raise BladPobierania("HTTP %d: %s" % (e.code, url))
            ost = e
            log("pobieranie %s: próba %d/%d nieudana (%s)" % (url, n, proby, e))
            if n == proby:
                raise BladPobierania("nie pobrano %s po %d próbach: %s" % (url, proby, e))
            spij(min(120.0, przerwa * 2 ** (n - 1)))
    m5, s256 = md5_i_sha256(part)
    if md5 and m5 != md5.lower():
        os.unlink(part)
        if os.path.exists(meta):
            os.unlink(meta)
        raise BladPobierania("suma md5 niezgodna z plikiem .md5 (jest %s, ma być %s); plik usunięty" % (m5, md5))
    rozmiar = os.path.getsize(part)
    os.replace(part, cel)
    if os.path.exists(meta):
        os.unlink(meta)
    return {"md5": m5, "sha256": s256, "bytes": rozmiar, "wznowiono": wznowiono, "ostatni_blad": str(ost) if ost else None}
