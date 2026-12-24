# Zmiany stylu mapy dla Apex 1.0.5 (zgłoszenia z jazdy 16.12)
Pliki: out/style-{moto,car}-{day,night}.json, style.json (= moto-day), sprite{,@2x}.{json,png}. Nazwy warstw bez zmian.
1. Tarcze numerów dróg: warstwy road-ref-motorway/-trunk/-primary/-secondary (symbol, source-layer roads). icon-image = shield-red | shield-yellow | shield-green z pola ref
   (pierwszy człon przed „;”): A…, S… czerwone z białym tekstem; E… zielone; numer ≥3 znaków (wojewódzkie) żółte z czarnym tekstem; reszta (krajowe) czerwone.
   icon-text-fit both, padding [1,4,1,4], rotation viewport, text-halo wyłączony. Nowe obrazy w sprite: shield-red/yellow/green (20x20 px @1x, 40x40 @2x, z metadanymi stretch/content).
2. Drogi gruntowe/ścieżki (brązowo-żółte kreski): warstwy beta-track i dod-gruntowe ukryte całkiem (layout.visibility none, id zostają). Decyzja Adriana 16.12: nie jeździmy nimi, Waze też ich nie pokazuje.
3. Ikony: warstwy signals i dod-znaki-ikona: icon-size ×1.3 (signals 0.65–1.105, dod-znaki-ikona 0.845–1.105). Kontrast: ikony ze sprite mają białe tło i obrys; bez zmian.
4. Odcinkowy pomiar prędkości NIE jest w kafelkach, tylko w plikach core/c_<lat10>_<lon10>.ntt (sekcja punktów): u32 id_osm, i32 lat1e6, i32 lon1e6, u8 rodzaj (1 fotoradar, 2 początek odcinka, 3 koniec odcinka, 4 sygnalizacja), u8 limit km/h, u16 nazwa, u16 para (łączy początek z końcem). Długości nie ma w danych; liczyć z pary punktów.
5. Tarcze przy etykiecie ref: zrobione w pkt 1 (to są warstwy etykiet ref).
Test: styl przechodzi walidację @maplibre/maplibre-gl-style-spec (0 błędów); wyrażenie koloru tarczy sprawdzone na refach A1, A1;E75, S7, 7, 7;E77, E 30, 933, 1234. Nie sprawdzone na urządzeniu (T797).
