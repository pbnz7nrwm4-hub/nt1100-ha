# mapgen: cała mapa na Macu (jeden skrypt)

Uruchomienie (Terminal na Macu, w oknie z tty, bo na końcu podpis pyta o hasło klucza wydawcy):
`python3 ~/apex-map-mac/mapgen/mapgen.py run`

Etapy (klucze jak w KROKI strony Stacji): przygotowanie → dane (IR) → core (emisja grafu) → kafle (kafle, adresy, miejsca, assemble) → kontrola (walidacja + podpis).
Wznawialne: etap z gotowym wynikiem jest pomijany; `--rebuild dane core kafle` wymusza ponowne liczenie.
Konfiguracja: `~/apex-map-mac/mapgen/params.json` (m.in. `approval_id`, `integration_only`).
Status dla agenta/Stacji: `~/apex-map-mac/agent-status.json` (pola 1.6.0: status, postep{procent,nr_kroku,kroków,pozostalo_s,koniec,kroki[]}, paczka{sha256,format_grafu,...}, zrodla[], bramki[], bramka_publikacji{tryb,dozwolone,powody}).
Bramka: `mapgen.py publish-check [--tryb integracja|publikacja]` (exit 0 = wolno). Egzekwuje podpis, files_sha256 i bramki. Ręczne potwierdzenia: `mapgen.py attest konsument ok --note "odczyt T797 PASS"`.
Czego mapgen NIE robi: nie publikuje, nie rusza CT100 ani Stacji, nie zapisuje hasła klucza.
