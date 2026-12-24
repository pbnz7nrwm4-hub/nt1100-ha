"""Etap 7 „dem_wikipedia”: miejsca z polskiej Wikipedii (miejsca.py, pamięć wiki-cache.json) i wysokości (dem.py, zoom 10).

Uzupełnianie opisów (dawny wiki_fill.py) jest tu, u źródła: miejsca.py przy błędzie sieci (np. HTTP 429) zostawia miejsce bez opisu
i nie zapisuje go w pamięci; poniżej brakujące tytuły są dociągane partiami z ponawianiem (Retry-After albo 30 s, 60 s, … do 10 min),
w limicie czasu (params.wiki_max_minut, domyślnie 60). Brak opisu po limicie nie zatrzymuje budowy (liczba w wyniku etapu).
Pamięć podręczna: BASE/zasoby/wiki/{wiki-cache.json, wikidata-cache.json} (kopia do pracy, po etapie dopisywana z powrotem),
kafle DEM: BASE/zasoby/dem (kopia do pracy, nowe kafle wracają do zasobów)."""
import importlib.util
import json
import os
import shutil
import sys
import time
import urllib.error

try:
    from . import _wspolne as W
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import _wspolne as W

NAZWA = "Wysokości i Wikipedia"
OCZEKIWANE_S = 1200
DEM_MAXZOOM = 10


def wejscia(ctx):
    return W.wejscia_wspolne(ctx, zalezy_od=("osm",), kod=("bin-pomocnicze/miejsca.py", "bin-pomocnicze/dem.py"),
                             dem_maxzoom=str(DEM_MAXZOOM))


def wczytaj_miejsca_py(sciezka):
    sys.dont_write_bytecode, stare = True, sys.dont_write_bytecode
    try:
        sp = importlib.util.spec_from_file_location("mapgen_miejsca", sciezka)
        m = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(m)
    finally:
        sys.dont_write_bytecode = stare
    return m


def _retry_after(e, domyslnie):
    ra = (e.headers or {}).get("Retry-After") if getattr(e, "headers", None) is not None else None
    return int(ra) if ra and str(ra).strip().isdigit() else domyslnie


def pobierz_z_ponawianiem(pobierz, tytuly, log=print, spij=time.sleep, prob=12):
    """pobierz(tytuly) z ponawianiem przy HTTP 429/503 (dawny wiki_fill.fetch). Inne błędy: wyjątek."""
    czekaj = 30
    for _ in range(prob):
        try:
            return pobierz(tytuly)
        except urllib.error.HTTPError as e:
            if e.code not in (429, 503):
                raise
            w = _retry_after(e, czekaj)
            log("Wikipedia: HTTP %d, czekam %d s" % (e.code, w))
            spij(w)
            czekaj = min(czekaj * 2, 600)
    raise RuntimeError("Wikipedia dalej odmawia (429)")


def uzupelnij_opisy(miejsca_p, cache_p, mj, log=print, max_s=3600, partia=10, pauza=1.0, spij=time.sleep, stop=None, pobierz=None,
                    zegar=time.time):
    """Dociąga opisy tytułów bez wpisu w pamięci (błędy sieci w miejsca.py), zapisuje pamięć po każdej partii i poprawia miejsca.json."""
    pobierz = pobierz or mj.pobierz_wiki
    d = W.czytaj_json(miejsca_p)
    cache = W.czytaj_json(cache_p, {})
    lista = d.get("miejsca") or []
    brak = sorted({m["t"] for m in lista if m.get("t") and not m.get("o")
                   and not (isinstance(cache.get(m["t"]), dict) and "d" in cache[m["t"]])})
    t0 = zegar()
    bledy = 0
    przerwano = ""
    for i in range(0, len(brak), partia):
        if stop and stop():
            przerwano = "STOP"
            break
        if zegar() - t0 > max_s:
            przerwano = "limit czasu"
            break
        part = brak[i:i + partia]
        try:
            for t, (o, z, dl) in pobierz_z_ponawianiem(pobierz, part, log=log, spij=spij).items():
                cache[t] = {"o": mj.skroc(o), "z": z, "d": int(dl or 0)}
        except RuntimeError as e:
            przerwano = str(e)
            break
        except Exception as e:  # noqa: BLE001 - jak w miejsca.py: błąd partii nie przerywa budowy
            bledy += 1
            log("Wikipedia: błąd partii %d: %s" % (i, e))
        W.zapisz_json(cache_p, cache, wciecie=None)
        if pauza:
            spij(pauza)
    n = 0
    for m in lista:
        c = cache.get(m.get("t"))
        if not m.get("o") and isinstance(c, dict) and c.get("o"):
            m["o"], m["z"], m["d"] = c.get("o", ""), c.get("z", ""), c.get("d", 0)
            n += 1
    d["bez_opisu"] = sum(1 for m in lista if not m.get("o"))
    d["ze_zdjeciem"] = sum(1 for m in lista if m.get("z"))
    tmp = miejsca_p + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, miejsca_p)
    return {"tytulow_do_pobrania": len(brak), "uzupelniono_miejsc": n, "bez_opisu": d["bez_opisu"], "bledy_partii": bledy,
            "przerwano": przerwano}


def _scal_pamiec(ctx, nazwa):
    """Pamięć z pracy wraca do zasobów (suma wpisów; wpis z tej budowy wygrywa), zapis atomowy + .sha256 obok."""
    src = W.p(ctx, nazwa)
    if not os.path.isfile(src):
        return 0
    dst = W.zasoby(ctx, "wiki", nazwa)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    stary = W.czytaj_json(dst, {})
    nowy = W.czytaj_json(src, {})
    if not isinstance(stary, dict) or not isinstance(nowy, dict):
        return 0
    stary.update(nowy)
    tmp = dst + ".tmp-%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(stary, f, ensure_ascii=False)
    os.replace(tmp, dst)
    with open(dst + ".sha256", "w") as f:
        f.write("%s  %s\n" % (W.sha256_pliku(dst), nazwa))
    return len(stary)


def _dem_do_zasobow(ctx):
    """Nowe kafle DEM (pobrane w tej budowie) kopiowane do BASE/zasoby/dem; istniejące nie są ruszane."""
    src, dst = W.p(ctx, "dem"), W.zasoby(ctx, "dem")
    n = 0
    for root, _, files in os.walk(src):
        for f in files:
            if not f.endswith(".png"):
                continue
            s = os.path.join(root, f)
            d = os.path.join(dst, os.path.relpath(s, src))
            if not os.path.exists(d):
                os.makedirs(os.path.dirname(d), exist_ok=True)
                shutil.copyfile(s, d + ".part")
                os.replace(d + ".part", d)
                n += 1
    return n


def wykonaj(ctx):
    W.usun_przebieg(ctx, "dem_wikipedia")
    W.usun(ctx, W.p(ctx, "miejsca.json"), W.p(ctx, "miejsca.json.tmp"), W.p(ctx, "miejsca-wiki.pbf"), W.p(ctx, "wiki-cache.json"),
           W.p(ctx, "wiki-cache.json.tmp"), W.p(ctx, "wikidata-cache.json"), W.p(ctx, "dem"), W.p(ctx, "evidence", "wikipedia-fill.json"))
    spec = W.spec(ctx)
    pbf = W.pbf(ctx)
    binp = W.przygotuj_bin(ctx)
    env = W.srodowisko(ctx)
    W.wymagaj("osmium", env)
    for n in ("wiki-cache.json", "wikidata-cache.json"):
        z = W.zasoby(ctx, "wiki", n)
        if os.path.isfile(z) and os.path.getsize(z) > 0:
            shutil.copyfile(z, W.p(ctx, n))
    ctx.szczegol("Wikipedia: miejsca.py")
    W.sh(ctx, [W.py(), "-B", os.path.join(binp, "miejsca.py"), pbf, W.p(ctx, "miejsca.json"), "--cache", W.p(ctx, "wiki-cache.json")],
         env=env, cwd=os.fspath(ctx.praca), dlugo=True)
    if not os.path.isfile(W.p(ctx, "miejsca.json")):
        raise W.blad("miejsca.py nie zapisał miejsca.json")
    mj = wczytaj_miejsca_py(os.path.join(binp, "miejsca.py"))
    max_s = float(W.params(ctx).get("wiki_max_minut", 60)) * 60
    ctx.szczegol("Wikipedia: uzupełnianie brakujących opisów")
    fill = uzupelnij_opisy(W.p(ctx, "miejsca.json"), W.p(ctx, "wiki-cache.json"), mj, log=lambda t: ctx.log("wiki: " + t),
                           max_s=max_s, stop=lambda: W.czy_stop(ctx))
    W.zapisz_json(W.p(ctx, "evidence", "wikipedia-fill.json"), fill)
    if fill["przerwano"] == "STOP":
        raise W.blad("zatrzymano (STOP) w trakcie uzupełniania opisów Wikipedii")
    wpisow = _scal_pamiec(ctx, "wiki-cache.json")
    # DEM: kopia (klon APFS) zasobów, dem.py dociąga brakujące kafle z5–z10
    if os.path.isdir(W.zasoby(ctx, "dem")):
        W.klonuj(W.zasoby(ctx, "dem"), W.p(ctx, "dem"))
    else:
        os.makedirs(W.p(ctx, "dem"))
    ctx.szczegol("DEM: dem.py (zoom %d)" % DEM_MAXZOOM)
    W.sh(ctx, [W.py(), "-B", os.path.join(binp, "dem.py"), os.fspath(ctx.praca), "--bbox", W.bbox_tekst(spec), "--maxzoom", str(DEM_MAXZOOM)],
         env=env, cwd=os.fspath(ctx.praca), dlugo=True)
    if not os.path.isdir(W.p(ctx, "dem", str(DEM_MAXZOOM))):
        raise W.blad("brak dem/%d po dem.py" % DEM_MAXZOOM)
    nowe = _dem_do_zasobow(ctx)
    d = W.czytaj_json(W.p(ctx, "miejsca.json"))
    info = ""
    if os.path.isfile(W.p(ctx, "dem", "info.txt")):
        with open(W.p(ctx, "dem", "info.txt")) as f:
            info = f.read().strip()
    W.zapisz_przebieg(ctx, "dem_wikipedia")
    return {"szczegol": "%d miejsc (bez opisu %d), DEM z%d%s" % (d.get("n", 0), d.get("bez_opisu", 0), DEM_MAXZOOM,
                                                              (", nowe kafle %d" % nowe) if nowe else ""),
            "miejsc": d.get("n"), "bez_opisu": d.get("bez_opisu"), "uzupelnianie": fill, "wiki_cache_wpisow": wpisow,
            "dem_info": info, "dem_nowe_kafle": nowe}
