"""Etap 6 „graf_emisja”: emit_disk.py emit → parity → structural (`python3 -I -B`, jak BUILD-CT100.sh i MAC-EMIT.sh),
ze świeżym scratch przy każdym przebiegu. Niedokończona graph-emission z nieudanej próby jest usuwana na starcie (tylko w
katalogu budowy). emit_disk.py sprawdza tożsamość kodu (PINS.json), IR (ir-manifest.json) i build-inputs.json (read_spec)."""
import os
import sys

try:
    from . import _wspolne as W
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import _wspolne as W

NAZWA = "Graf: emisja i kontrola"
OCZEKIWANE_S = 2200
FAZY = ("emit", "parity", "structural")


def wejscia(ctx):
    # Tożsamość IR = przebieg etapu graf_ir (z zapisaną sumą ir-manifest.json), NIE suma pliku ir/ir-manifest.json liczona teraz:
    # assemble.py (etap 11) przenosi ten plik do evidence/, więc po składaniu suma „teraz” dawałaby „brak”, etap uruchamiałby się
    # przy każdym „Wznów”, kasował graph-emission i kończył błędem, którego nie da się naprawić bez budowy od zera.
    return W.wejscia_wspolne(ctx, zalezy_od=("osm", "overture", "graf_ir"), kod=("graph", "build_inputs.py"),
                             ir_manifest=W.czytaj_json(W.p(ctx, "przebiegi", "graf_ir.json"), {}).get("ir_manifest_sha256") or "brak")


def wykonaj(ctx):
    # najpierw kontrola wejścia, dopiero potem sprzątanie: bez IR nie wolno skasować gotowej graph-emission
    if not os.path.isfile(W.p(ctx, "ir", "ir-manifest.json")):
        if os.path.isfile(W.p(ctx, "evidence", "NATIONAL-ir-manifest.json")):
            raise W.blad("IR tej budowy został już przeniesiony do dowodów przez składanie paczki (assemble.py), więc emisji grafu "
                         "nie da się powtórzyć w tym katalogu budowy. Zbuduj mapę od zera.")
        raise W.blad("brak ir/ir-manifest.json: najpierw etap „graf_ir”")
    W.usun_przebieg(ctx, "graf_emisja")
    W.usun(ctx, W.p(ctx, "graph-emission"), W.p(ctx, "scratch", "emisja"), W.p(ctx, "evidence", "graph-emission.sha256"),
           W.p(ctx, "evidence", "emission-ir-manifest.sha256"))
    spec = W.spec(ctx)
    W.read_spec_operatora(ctx, W.p(ctx, "build-inputs.json"))
    env = W.srodowisko(ctx, APEX_SQLITE_CACHE_MIB=W.params(ctx).get("sqlite_cache_mib", W.SQLITE_CACHE_MIB))
    sc = W.p(ctx, "scratch", "emisja")
    os.makedirs(sc)
    env["SQLITE_TMPDIR"] = sc
    os.makedirs(W.p(ctx, "graph-emission"))
    em = os.path.join(W.operator(ctx), "graph", "durable", "emit_disk.py")
    for i, faza in enumerate(FAZY, 1):
        ctx.szczegol("emisja grafu: %s (%d/3)" % (faza, i))
        with W.Monitor(ctx, lambda f=faza: "emisja grafu %s: graph-emission %s, scratch %s"
                       % (f, W.gb(W.rozmiar_drzewa(W.p(ctx, "graph-emission"))), W.gb(W.rozmiar_drzewa(sc))), co=60):
            W.sh(ctx, [W.py(), "-I", "-B", em, faza, W.p(ctx, "ir"), W.p(ctx, "graph-emission"), sc], env=env, dlugo=True)
    pr = W.czytaj_json(W.p(ctx, "graph-emission", "binary-ir-parity.json"), {})
    sr = W.czytaj_json(W.p(ctx, "graph-emission", "binary-reference-read.json"), {})
    gm = W.czytaj_json(W.p(ctx, "graph-emission", "offline-reference", "graph", "manifest.json"), {})
    if pr.get("status") != "PASS_BINARY_IR_PARITY_ONLY" or sr.get("status") != "PASS_BINARY_REFERENCE_STRUCTURAL_READ_ONLY":
        raise W.blad("kontrola emisji: parity %s, structural %s" % (pr.get("status"), sr.get("status")))
    gid = gm.get("graph_generation_id")
    if not gid or gid != pr.get("graph_generation_id") or gid != sr.get("graph_generation_id"):
        raise W.blad("graph_generation_id niezgodny między manifestem, parity i structural")
    sumy = W.sumy_drzewa(W.p(ctx, "graph-emission"))
    with open(W.p(ctx, "evidence", "graph-emission.sha256"), "w") as f:
        f.write("".join("%s  graph-emission/%s\n" % (h, n) for n, h in sorted(sumy.items())))
    irm = W.sha256_pliku(W.p(ctx, "ir", "ir-manifest.json"))
    with open(W.p(ctx, "evidence", "emission-ir-manifest.sha256"), "w") as f:
        f.write(irm + "\n")
    W.usun(ctx, sc)
    W.zapisz_przebieg(ctx, "graf_emisja", graph_generation_id=gid)
    return {"szczegol": "%d węzłów, %d krawędzi, %s" % (sr.get("nodes", 0), sr.get("edges", 0), gid[:12]),
            "graph_generation_id": gid, "nodes": sr.get("nodes"), "edges": sr.get("edges"), "groups": sr.get("groups"),
            "pliki": len(sumy), "ir_manifest_sha256": irm, "osm_release": spec["osm_release"]}
