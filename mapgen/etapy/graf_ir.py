"""Etap 5 „graf_ir”: wyciąg dróg (osmium tags-filter), domknięcie odwołań (check-refs, reguła R4.1), `osmium cat -f osm`,
kompilator IR compile_disk.py (reguła bramki R4 = ostrzeżenia), bramka: PASS, 0 blokad, 0 brakujących członków.

Okno czasu grafu (--start/--end) i TZIF są zamrożone w graph/PINS.json („separate contract renewal required”): dane OSM
spoza okna = stop z komunikatem, bez liczenia grafu. Dawne stałe rozmiary i suma .osm z CT100 (MAC-IR.sh) zniknęły:
tożsamość to sumy liczone tu i zapisane w evidence/routing-input.sha256."""
import json
import os
import subprocess
import sys

try:
    from . import _wspolne as W
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import _wspolne as W

NAZWA = "Graf: IR i bramka"
OCZEKIWANE_S = 3500
FILTR_DROG = ["w/highway", "w/route=ferry", "r/type=restriction*"]
NAGLOWEK_OPCJE = ("osmosis_replication_sequence_number", "osmosis_replication_timestamp", "osmosis_replication_base_url")


def wejscia(ctx):
    return W.wejscia_wspolne(ctx, zalezy_od=("osm", "overture"), kod=("graph", "build_inputs.py"), filtr=FILTR_DROG)


def sprawdz_naglowek(spec, info):
    s = spec["poland"]["header"]
    h = info["header"]
    if h["boxes"] != s["boxes"] or any(h["option"].get(k) != s["option"].get(k) for k in NAGLOWEK_OPCJE):
        raise W.blad("nagłówek PBF różni się od build-inputs.json (inny plik niż pobrany w etapie „osm”)")


def ocen_bramke(gate, kod_refs):
    """Bramka po kompilacji. Zwraca opis; BladEtapu z liczbami w kategoriach, gdy nie wolno emitować grafu."""
    ok = gate.get("status") == "PASS" and gate.get("compiler_blockers") == 0 and gate.get("source_missing_members") == 0
    if not ok:
        kat = gate.get("blocker_breakdown") or {}
        lista = ", ".join("%s %d" % (k, v) for k, v in sorted(kat.items())) or "brak podziału"
        raise W.blad("bramka IR: status %s, blokady %s (%s), brakujący członkowie relacji %s. Graf nie jest emitowany; "
                     "szczegóły: ir/source-ledger.jsonl i ir/pre-generation-gate.json. Decyzję podejmuje Adrian."
                     % (gate.get("status"), gate.get("compiler_blockers"), lista, gate.get("source_missing_members")))
    if kod_refs == 1:
        # R4.1 (14.12): check-refs=1 tylko jako ostrzeżenie, gdy IR jawnie rozlicza pominiętych członków
        if not (gate.get("source_missing_members_ignored", 0) > 0 and bool(gate.get("warning_policy"))):
            raise W.blad("osmium check-refs zgłosił brakujące odwołania (kod 1), a IR ich nie rozlicza (reguła R4.1: "
                         "source_missing_members_ignored > 0 i warning_policy). Graf nie jest emitowany.")
        return "check-refs=1 przyjęty jako ostrzeżenie (R4.1): pominięci członkowie %d" % gate["source_missing_members_ignored"]
    if kod_refs != 0:
        raise W.blad("osmium check-refs: kod %s" % kod_refs)
    return "check-refs=0"


def _postep(ctx):
    sc = W.p(ctx, "scratch", "ir")
    baza = W.rozmiar_drzewa(sc, r"\.sqlite")
    spool = W.rozmiar_drzewa(sc, r"\.spool$")
    return "kompilator IR: baza %s, spool %s, ir/ %s" % (W.gb(baza), W.gb(spool), W.gb(W.rozmiar_drzewa(W.p(ctx, "ir"))))


def wykonaj(ctx):
    W.usun_przebieg(ctx, "graf_ir")
    for n in ("routing-poland.pbf", "routing-poland.osm", "routing-poland.osm.part", "ir", "scratch/ir", "graph-dependencies.json",
              "evidence/routing-refcheck.log", "evidence/routing-refcheck.exit", "evidence/routing-input.sha256",
              "evidence/refcheck-warning-gate.json", "evidence/graph-dependencies.json", "evidence/ir.sha256"):
        W.usun(ctx, W.p(ctx, n))
    spec = W.spec(ctx)
    pins = W.piny(ctx)
    okno = W.sprawdz_okno_czasu(spec, pins)
    pbf = W.pbf(ctx)
    W.przygotuj_bin(ctx)
    env = W.srodowisko(ctx, APEX_SQLITE_CACHE_MIB=W.params(ctx).get("sqlite_cache_mib", W.SQLITE_CACHE_MIB))
    W.wymagaj("osmium", env)
    op = W.operator(ctx)
    rs = W.p(ctx, "routing-source.json")
    if not os.path.isfile(rs):
        raise W.blad("brak routing-source.json: najpierw etap „overture”")
    r = subprocess.run(["osmium", "fileinfo", "-j", pbf], capture_output=True, text=True, env=env)
    if r.returncode != 0:
        raise W.blad("osmium fileinfo: %s" % r.stderr.strip()[-300:])
    info = json.loads(r.stdout)
    W.zapisz_json(W.p(ctx, "evidence", "poland-pbf-info.json"), info)
    sprawdz_naglowek(spec, info)
    wersja_osmium = subprocess.run(["osmium", "--version"], capture_output=True, text=True, env=env).stdout.strip()
    import sqlite3
    code = {k: v for k, v in sorted(W.sumy_drzewa(os.path.join(op, "graph")).items()) if k.endswith((".py", ".json", ".tzif", ".patch"))}
    W.zapisz_json(W.p(ctx, "graph-dependencies.json"), {"stage": "GRAPH2_GLOBAL_DISK_V1", "source": W.czytaj_json(rs),
                                                        "code": {"graph/" + k: v for k, v in code.items()}, "coverage": pins["coverage"],
                                                        "python": sys.version, "sqlite": sqlite3.sqlite_version, "osmium": wersja_osmium},
                  sortuj=True)

    ctx.szczegol("osmium tags-filter (drogi)")
    W.sh(ctx, ["osmium", "tags-filter", pbf] + FILTR_DROG + ["-o", W.p(ctx, "routing-poland.pbf")], env=env, dlugo=True)
    ctx.szczegol("osmium check-refs")
    # check-refs: kod 1 = brakujące odwołania (dopuszczalne wg R4.1), więc kod zapisujemy sami, a ctx.sh widzi 0
    W.sh(ctx, ["sh", "-c", 'osmium check-refs -r "$1" > "$2" 2>&1; echo $? > "$3"', "check-refs", W.p(ctx, "routing-poland.pbf"),
               W.p(ctx, "evidence", "routing-refcheck.log"), W.p(ctx, "evidence", "routing-refcheck.exit")], env=env, dlugo=True)
    try:
        with open(W.p(ctx, "evidence", "routing-refcheck.exit")) as f:
            kod_refs = int(f.read().strip())
    except (OSError, ValueError):
        raise W.blad("osmium check-refs nie zostawił kodu wyjścia")
    with open(W.p(ctx, "evidence", "routing-refcheck.log"), errors="replace") as f:
        ogon = f.read()[-2000:]
    ctx.log("graf_ir: check-refs kod %d; %s" % (kod_refs, " | ".join(ogon.strip().splitlines()[-5:])))
    if kod_refs > 1:
        raise W.blad("osmium check-refs: błąd wykonania (kod %d), zob. evidence/routing-refcheck.log" % kod_refs)
    ctx.szczegol("osmium cat -f osm")
    W.sh(ctx, ["osmium", "cat", W.p(ctx, "routing-poland.pbf"), "-f", "osm", "-o", W.p(ctx, "routing-poland.osm.part")], env=env, dlugo=True)
    os.replace(W.p(ctx, "routing-poland.osm.part"), W.p(ctx, "routing-poland.osm"))
    sumy = {n: W.sha256_pliku(W.p(ctx, n)) for n in ("routing-poland.pbf", "routing-poland.osm")}
    with open(W.p(ctx, "evidence", "routing-input.sha256"), "w") as f:
        f.write("".join("%s  %s\n" % (h, W.p(ctx, n)) for n, h in sorted(sumy.items())))
    ctx.log("graf_ir: wyciąg dróg %s (pbf %s, osm %s); %s" % (W.gb(os.path.getsize(W.p(ctx, "routing-poland.osm"))),
                                                           sumy["routing-poland.pbf"][:12], sumy["routing-poland.osm"][:12], wersja_osmium.splitlines()[0] if wersja_osmium else ""))
    os.makedirs(W.p(ctx, "scratch", "ir"))
    ctx.szczegol("kompilator IR (godziny)")
    start, koniec = pins["coverage"]
    with W.Monitor(ctx, lambda: _postep(ctx), co=60):
        W.sh(ctx, [W.py(), "-B", os.path.join(op, "graph", "durable", "compile_disk.py"), "--xml", W.p(ctx, "routing-poland.osm"),
                   "--out", W.p(ctx, "ir"), "--source", rs, "--start", str(start), "--end", str(koniec),
                   "--tzif", os.path.join(op, "graph", "Europe-Warsaw.tzif"), "--scratch", W.p(ctx, "scratch", "ir")],
             env=env, dlugo=True)
    gate_p = W.p(ctx, "ir", "pre-generation-gate.json")
    if not os.path.isfile(gate_p) or not os.path.isfile(W.p(ctx, "ir", "ir-manifest.json")):
        raise W.blad("kompilator IR nie zapisał ir/pre-generation-gate.json albo ir/ir-manifest.json")
    gate = W.czytaj_json(gate_p)
    opis = ocen_bramke(gate, kod_refs)
    if kod_refs == 1:
        W.zapisz_json(W.p(ctx, "evidence", "refcheck-warning-gate.json"), gate)
    ir_sumy = W.sumy_drzewa(W.p(ctx, "ir"))
    with open(W.p(ctx, "evidence", "ir.sha256"), "w") as f:
        f.write("".join("%s  %s\n" % (h, n) for n, h in sorted(ir_sumy.items())))
    # duże pliki pośrednie (suma .osm zapisana wyżej); pbf wyciągu zostaje jako dowód
    W.usun(ctx, W.p(ctx, "routing-poland.osm"), W.p(ctx, "scratch", "ir"))
    for n in ("routing-source.json", "graph-dependencies.json"):
        with open(W.p(ctx, n), "rb") as a, open(W.p(ctx, "evidence", n), "wb") as b:
            b.write(a.read())
    W.zapisz_przebieg(ctx, "graf_ir", ir_manifest_sha256=ir_sumy.get("ir-manifest.json"))
    ostrz = gate.get("accepted_warnings") or {}
    return {"szczegol": "bramka PASS, 0 blokad, %d krawędzi, ostrzeżenia %d" % (gate.get("edges", 0), sum(ostrz.values())),
            "gate": {k: gate.get(k) for k in ("status", "compiler_blockers", "source_missing_members", "source_missing_members_ignored",
                                              "accepted_warnings", "edges", "groups", "nodes", "ledger_rows")},
            "check_refs": kod_refs, "check_refs_opis": opis, "okno_czasu": okno, "routing_input_sha256": sumy,
            "ir_manifest_sha256": ir_sumy.get("ir-manifest.json"), "osmium": wersja_osmium}

