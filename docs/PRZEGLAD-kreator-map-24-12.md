# Przegląd kreatora map i paczki mapy (24.12.2026) – tylko odczyt, bez budowy

Źródło: nt1100-ha main b8bd18a, mapgen/. Testy mapgen: 77 OK (25 s, offline). Nic nie zbudowano ani nie zmieniono.

## Wniosek
Kreator (mapgen 2) jest kompletny i spójny z kontraktem: 12 etapów, wznawianie, stop, podpis osobno, publikacja zablokowana domyślnie.
Mapa NIE jest „dopracowana”: cztery punkty z listy uwag są w kodzie, ale nie zbudowane/niezweryfikowane na T797, dwa wymagają decyzji.
Aplikacja 1.0.28 przemalowuje styl sama, więc przebudowa mapy jest potrzebna tylko dla DANYCH (nie wyglądu).

## Co jest w mapie (FAKT: etapy/_wspolne.py:32–38, kafle.py, apex-build-prg.sh)
Drogi, budynki pełne, wodą/lądy, granice PRG, tunele, limity, pasy, gruntowe (ukryte stylem), promy, znaki STOP/przejazdy/brody,
szczyty, źródła, stacje, parkingi, światła, bary, szlabany; POI dodatkowe: postój, usługi, kemping; spis miejsc z urzędami (rodzaje 26–30).

## Lista z kolejnością
1. **Lasy i drzewa – BRAK w profilu mapgen 2 (FAKT).** PROFIL_MAPY nie ustawia MAPA_APEX_DRZEWA, _SZPALERY ani _DRZEWA_LAS_MB; domyślnie 0 w apex-build-prg.sh:97,134. Mechanizm istnieje (30.11, ok. 4,6 B/drzewo, budżet MB). Adrian chciał drzew w lasach i parkach. Potrzebna decyzja: budżet MB (HIPOTEZA: kilkadziesiąt MB wystarczy; limit rozmiaru paczki do sprawdzenia). Mała zmiana profilu, ale wydłuża etap kafli.
2. **Urzędy/poczty/banki/policja/sądy (ustalenie 30.11) – W KODZIE, niezbudowane (FAKT).** build_map.py:225–229, poi_engine.py:23. Zostało sprawdzić w gotowej paczce: czy a_poi.nta ma rodzaje 26–30 i czy aplikacja je szuka. Test = pierwsza budowa mapgen 2 na Macu po scaleniu.
3. **Limit poi.json 24 MB – ucina dane (FAKT, build_map.py:1610–1611; decyzja Adriana otwarta od 18.12).** Rodzaje 26–30 mają niski priorytet, więc przy ucięciu mogą wypaść. Raport: poi.json.raport.json (liczba uciętych). Decyzja: podnieść limit / skrócić pola / filtr. Zależy od pkt 1 (drzewa konkurują o rozmiar paczki, nie o poi.json).
4. **U6 tarcze dróg – zrobione w stylu (FAKT: kafle.py patch_styl, ZMIANY-STYLU-1.0.5.md), niezweryfikowane na T797.** Zgodnie z wpisem z 29.11 Adrian chciał barw wg rodzaju: autostrada niebieska, ekspresowa zielona, krajowa czerwona, wojewódzka żółta. Kod daje: A i S czerwone, E zielone, ≥3 znaki żółte, reszta czerwone. Autostrada nie jest niebieska, ekspresowa nie jest zielona (HIPOTEZA: rozbieżność z ustaleniem 29.11; zielone dostają tylko trasy E). Do decyzji Adriana.
5. **Tabliczki tras E – częściowo (FAKT).** Tarcza „E” zielona jest w stylu (ref zaczynający się od E). Pierwszy człon ref przed „;” – więc „A1;E75” pokaże tylko A1, a E75 się nie pokaże (HIPOTEZA: akceptowalne, do potwierdzenia na jeździe).
6. **U3 nazwy ulic – poprawione w stylu** (LABEL_SCALE 1,2, obrys 3, kolor dzień), bez pomiaru czytelności na T797. Po 1.0.28 prawdopodobnie przejęte przez przemalowanie w aplikacji (HIPOTEZA).
7. **U8 podwójny STOP – NIE rozwiązane w danych (FAKT: apex-prep-vector.py:270 emituje każdy węzeł highway=stop osobno, bez scalania).** Aplikacja ma obejście (bez nakładania, MapLayers.enlargeRoadSigns), ale źródło to dane: dwa węzły STOP na jednym skrzyżowaniu (po jednym na kierunek). Poprawka u źródła: scalanie punktów bliżej niż ok. 15 m (HIPOTEZA wartości; do zmierzenia na próbce). Mała zmiana w apex-prep-vector.py + test.
8. **Czas budowy.** Sumy OCZEKIWANE_S etapów ≈ 5 h (kafle 4700 s, graf IR 3500 s, graf emisja 2200 s, rdzeń 2000 s, Overture 1800 s). Pomiar: pierwsza udana budowa 18.12 = 3 h 56 min (pamięć). Szacunek ma więc zapas ok. 25%, mapgen nadal nie ma budowy po poprawkach 6bb5375/ad59697.
9. **Publikacja.** Domyślnie integration_only=true: paczka „tylko integracyjna”, Stacja odmawia publikacji, podpis tylko podpisuje (nic nie podmienia), niezgodność integration_only params↔paczka = odmowa (pakiet.py:669). Dla paczki na tablet trzeba jednej świadomej zmiany w params.json + nowej budowy (FAKT; jest to zabezpieczenie, nie błąd).
10. **Zależność od Maca.** Budowa wymaga osmium, tippecanoe, Pythona ≥3.11 dla Overture (venv), ≥80 GB miejsca; błędy etapów trafiają do Stacji. Nic tu nie wymaga zmian.

## Proponowana kolejność działań (po słowie Adriana)
A. Decyzje Adriana: (1) budżet drzew/lasów, (2) limit poi.json, (3) kolory tarcz (autostrada niebieska?).
B. Jedna zmiana w kodzie: scalanie STOP (pkt 7) + profil drzew (pkt 1) + kolory tarcz (pkt 4) + testy.
C. Scalenie mapgen etapu 2 i poprawki „Bliska” (6bb5375) w S6Vi, jedna budowa od zera na Macu (ok. 4–5 h, bez publikacji).
D. Weryfikacja paczki: urzędy w a_poi.nta, raport poi.json.raport.json, tarcze i STOP na T797 (nazwy ulic, E-tabliczki).
E. Dopiero potem podpis i publikacja.

Nie sprawdzono: faktycznej zawartości ostatniej opublikowanej paczki (brak pliku w kontenerze), działania stylu na T797.
