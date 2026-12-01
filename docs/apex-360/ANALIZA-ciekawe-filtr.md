# Analiza: czy filtrować „Ciekawe miejsca” (wpisy bez opisu / zdjęcia, szum „Krzyż przydrożny” x6) – 1.12.2026
Status: TYLKO ANALIZA. Kodu aplikacji nie zmieniano, nic nie commitowano. Uzupełnienie `PROPOZYCJA-ciekawe-miejsca.md`.

## 0. Najważniejsze zastrzeżenie: liczb z faktycznego pliku NIE MA
Faktycznego `ciekawe.json` (ani `miejsca.json`, `map.zip`, `raport.json`) nie ma w tej piaskownicy: szukałem w /mnt/project-files (też w paczkach .zip), w klonie nt1100-ha i w całym systemie. Plik powstaje na Macu/serwerze (.29: `$WWW/miejsca.json`, paczka przez `apex-paczka.sh`). Piaskownica nie ma też sieci (pl.wikipedia, Wikidata, Overpass: brak połączenia), więc zasięgu Wikidata/Commons nie dało się zmierzyć.
Dlatego: w tym dokumencie są (a) liczby POTWIERDZONE z dokumentów i kodu, (b) ewidentnie oznaczone SZACUNKI, (c) gotowy skrypt `ciekawe-filtr-licz.py`, który po podaniu pliku policzy wszystko z pkt 1–3 (uruchomienie ~1 s). Tabele „do uzupełnienia” wypełni on, nie ja z pamięci.

Uruchomienie (na urządzeniu z plikiem, np. po wyciągnięciu z map.zip):
`python3 /mnt/project-files/nt1100/navitel-t797/apex-360/ciekawe-filtr-licz.py ciekawe.json --md`
Wypisze: rozkład po `k` (wpisy / opis / zdjęcie / link `w` / generyczne), top 15 nazw, wynik 3 reguł i tabelę dla pięciu okolic, plus po 10 losowych przykładów „zostaje / odpada”. Skrypt sprawdziłem tylko na danych sztucznych (działa), nie na prawdziwych.

## 1. Co wiadomo na pewno (z kodu i dokumentów)
| Fakt | Źródło |
|---|---|
| 3474 wpisów (Śląsk), 386 ze zdjęciem `z` = 11,1% | APEX-generator-map-wymagania.md (l. 6, 38) |
| Każdy wpis z Wikipedii ma artykuł (filtr OSM `wikipedia=pl:...`), więc ma pole `w` (link) w 100%; opis `o` pusty tylko gdy API zawiodło | miejsca.py `wybierz()`, apex-dodatki.py `ciekawe()` |
| Grupy `k` z Wikipedii: zamki, muzea, widoki, przyroda, zabytki, przelecze (od 30.11) | miejsca.py `GRUPY` |
| Wpisy „dokładane z OSM” to grupy `atrakcje` (tourism=attraction, historic=ruins) i `krzyze` (historic=wayside_cross); zawsze `t=""`, bez `z`, bez `w`; nazwa domyślna „Krzyż przydrożny” / „Atrakcja” / „Ruiny” gdy OSM nie ma name | apex-dodatki.py `ciekawe_osm()` |
| Ta ścieżka jest opcjonalna: działa tylko gdy profil ustawia `MAPA_APEX_CIEKAWE_DODATKOWE` (limit wpisów wtedy 80000 zamiast 20000) | apex-paczka.sh l. 72–81, apex-dodatki.py l. 158 |
| Parser aplikacji czyta tylko n, lat, lon, k, t, z; `w` ignoruje | PROPOZYCJA l. 6 |

Wnioski z faktów:
1. Liczba 3474 / 386 opisuje paczkę „z Wikipedii”. Jeśli Adrian widzi 6x „Krzyż przydrożny”, to jego paczka ma już dołożone grupy OSM (3474 jest wtedy liczbą bazową, nie całkowitą) – trzeba sprawdzić `raport.json` paczki (`ciekawe.wedlug_grup`): to jedna liczba, która rozstrzyga skalę szumu.
2. Wpisy z Wikipedii prawie nigdy nie są „bez opisu” (Wikipedia ma wstęp do niemal każdego artykułu; brak `o` to głównie błąd sieci przy budowie – pole `bez_opisu` w `miejsca.json` mówi, ile ich jest). „Brak opisu” w aplikacji = prawie wyłącznie wpisy z OSM. To ważne: filtr „ma opis LUB zdjęcie” prawie dokładnie pokrywa się z filtrem „pochodzi z Wikipedii”.
3. Zdjęcie ma tylko ok. 11% wpisów z Wikipedii, więc „zdjęcie” jako warunek nie ratuje niczego ponad opis; jest sygnałem rankingowym (większa waga), nie filtrem.
4. **Zakopane i Bieszczady: ten plik ich prawdopodobnie nie obejmuje** (opis: „3474 na Śląsku”). Test „czy lista nie robi się pusta” tam da 0 niezależnie od filtra – to kwestia zasięgu paczki, nie reguły. Oceniać trzeba na paczce z tymi regionami (generator: `--bbox`/`--pbf` albo cała Polska).

## 2. Rozkład po grupach i nazwach – DO WYPEŁNIENIA SKRYPTEM
| k | wpisów | z opisem | ze zdjęciem | z `w` | generyczne |
|---|---|---|---|---|---|
| zamki, muzea, widoki, przyroda, zabytki, przelecze | [skrypt] | zwykle ≈ wszystkie | łącznie 386 | ≈ wszystkie | ≈ 0 |
| atrakcje, krzyze (jeśli w paczce) | [skrypt] | 0 | 0 | 0 | krzyze ≈ wszystkie |
| RAZEM | 3474 + OSM | [skrypt] | 386 | [skrypt] | [skrypt] |

Definicja „generyczna” w skrypcie: nazwa z listy {krzyż przydrożny, krzyż, kapliczka (przydrożna), pomnik, figura (przydrożna), atrakcja, ruiny, tablica pamiątkowa, obelisk, cmentarz, mogiła} ALBO nazwa występująca ≥ 5 razy w pliku (łapie nieznane warianty). Top 15 nazw: wypisuje skrypt (spodziewane na czele: „Krzyż przydrożny”, „Atrakcja”, „Ruiny”, potem „Kapliczka”, „Pomnik”).

## 3. Reguła filtra i rankingu
Trzy sygnały na wpis: `t` ≥ 20 znaków (opis), `z` (zdjęcie), grupa rzadka (widoki, przelecze, zamki, przyroda, muzea – ich w okolicy jest mało, więc pusta lista bardziej boli niż szum).
- **A (ostra):** pokaż, gdy NIE generyczny i (opis LUB zdjęcie).
- **B (rekomendowana):** jak A, plus rzadka grupa nawet bez opisu; wpisy generyczne zgrupowane w jedną pozycję „Krzyże przydrożne (N) · najbliższy 140 m” na końcu listy, po dotknięciu rozwija się lista; przełącznik „Pokaż wszystkie” (domyślnie wyłączony, zapamiętany).
- **C (łagodna):** pokaż wszystko poza generycznymi (te zgrupowane), sortowanie wg wagi; bez filtra „opis/zdjęcie”.
Ranking (wszystkie warianty): waga = 3 pkt zdjęcie + 2 pkt opis + 1 pkt rzadka grupa, następnie odległość; bez wag losowych. Dla wpisów z Wikipedii można dołożyć `waga` z długości artykułu (jest w generatorze jako `d`, ale nie trafia do `ciekawe.json`; patrz pkt 5).

Test pustej listy – tabela do wypełnienia skryptem (promień 6 km, Bieszczady 15 km):
| Okolica | wszystkie | A | B | C | generyczne (→ 1 pozycja) |
|---|---|---|---|---|---|
| Bieruń 50.09, 19.09 | [skrypt] | [skrypt] | [skrypt] | [skrypt] | [skrypt] |
| Katowice | [skrypt] | | | | |
| Pszczyna | [skrypt] | | | | |
| Zakopane | prawdopodobnie 0 (poza zasięgiem Śląska) | | | | |
| Bieszczady | prawdopodobnie 0 (jw.) | | | | |
Reguła bezpieczeństwa przeciw pustej liście (niezależnie od wariantu): gdy po filtrze zostaje < 5 wpisów w promieniu, ekran dolicza następne najbliższe wpisy odfiltrowane („Mniej istotne”), a gdy nie ma nic – komunikat „Brak ciekawych miejsc w promieniu X km. Zwiększ zasięg / Pokaż wszystkie”. Wtedy lista nigdy nie jest pusta, a szum nie wypycha treści.

## 4. Przykłady do oceny przez Adriana
Nie mogę podać prawdziwych (brak pliku). Skrypt z `--md` wypisze po 10 losowych: „zostają” (reguła B) i „odpadają”. Oczekiwany kształt: zostają „Zamek w Pszczynie – opis + zdjęcie”, „Wieża widokowa … – opis”, „Przełęcz … – opis”; odpadają „Krzyż przydrożny” (x N, zgrupowane), „Atrakcja”, „Ruiny” bez nazwy i opisu, „Kapliczka” z OSM bez opisu. Do akceptacji: Adrian przegląda te 20 linijek zanim reguła pójdzie do kodu.

## 5. Co dałoby wzbogacenie w generatorze (Wikidata, Commons)
Zmierzyć się nie dało (sieć). Rozumowanie, bez liczb zmyślonych:
- Wpisy z Wikipedii: opis i zdjęcie są już pobierane (API `extracts|pageimages`). Wikidata tu dodaje tylko: zdjęcie P18 gdy artykuł nie ma obrazka (część z pozostałych ~89% bez `z`) i opis krótki (`description`, np. „zamek w Pszczynie”) jako zapas, gdy wstęp pusty. Największy zysk: **uzupełnić `z` z Commons (P18 lub `wikimedia_commons=`) dla wpisów, które już mają `w`** – to „darmowy” zysk bez nowych źródeł.
- Wpisy OSM (krzyże, atrakcje): zasięg zależy od tagów `wikidata=`, `wikimedia_commons=`, `image=`, `inscription=`, `description=`, `start_date=` w OSM. Krzyże przydrożne rzadko mają `wikidata`; opisy `inscription`/`description` – tak samo rzadko. Szacunek z doświadczenia (NIE pomiar): pojedyncze procenty krzyży, kilkanaście–kilkadziesiąt procent „atrakcji” i ruin ma jakiś tag opisowy. Zmierzyć dokładnie jedną komendą na tym samym pbf: `osmium tags-filter region.pbf nwr/historic=wayside_cross` + policzyć obiekty z `wikidata|wikimedia_commons|image|inscription|description` (to ten sam jsonl, który apex-paczka.sh już tworzy: `ciekawe-osm.jsonl`; wystarczy `jq` po tagach – skrypt do dopisania w 10 linijkach).
- Wniosek: wzbogacenie uratuje mało krzyży, ale poprawi ~89% wpisów z Wikipedii bez zdjęcia. Wartościowsze od ratowania szumu.

## 6. Rekomendacja końcowa
Pokazywać domyślnie wariant B: wpisy z artykułem Wikipedii (opis, link) oraz rzadkie rodzaje (widok, przełęcz, zamek, przyroda, muzeum) także bez opisu, a wpisy generyczne z OSM (krzyż przydrożny, kapliczka, pomnik, „Atrakcja”, „Ruiny” bez nazwy) zgrupować w jedną pozycję „Krzyże przydrożne (N)” na końcu listy, z przełącznikiem „Pokaż wszystkie” (domyślnie wyłączony, zapamiętany). Zabezpieczenie: poniżej 5 wpisów dolicz następne najbliższe z „Mniej istotne”, a przy zerze komunikat z propozycją większego promienia – lista nigdy nie jest pusta. Zdjęcie służy do rankingu, nie do filtrowania (tylko ok. 11% wpisów je ma). Przed wdrożeniem jedna weryfikacja: uruchomić `ciekawe-filtr-licz.py` na prawdziwym `ciekawe.json` i `raport.json` (skala szumu OSM, liczby dla Bierunia/Katowic), oraz sprawdzić, czy paczka obejmuje Zakopane i Bieszczady.

## 7. Trzy warianty reguły i ich wady
| | A ostra (opis LUB zdjęcie, bez generycznych) | B rekomendowana (A + rzadkie grupy, generyczne zgrupowane, „Pokaż wszystkie”) | C łagodna (wszystko poza generycznymi, ranking) |
|---|---|---|---|
| Zaleta | Najczystsza lista, zero szumu | Czysta lista i nie traci rzadkich miejsc (punkt widokowy bez opisu zostaje) | Najpełniejsza, najmniej decyzji do utrzymania |
| Wada | Wycina punkt widokowy / przełęcz bez opisu (stąd w rzadkim terenie lista może zrobić się pusta, np. Bieszczady) | Trzeba utrzymać listę nazw generycznych i grup rzadkich; dodatkowy element UI (pozycja zbiorcza + przełącznik) | Wpisy OSM bez opisu („Atrakcja”, „Ruiny”) nadal zaśmiecają; wraca problem „brak opisu” |
| Ryzyko pustej listy | Wysokie poza Śląskiem | Niskie (plus reguła minimum 5) | Najniższe |
| Praca | S | M (pozycja zbiorcza, przełącznik) | S |

## 8. Zmiany po stronie generatora, które ułatwiłyby filtr (propozycja, nie wykonane)
1. Zapisać w `ciekawe.json` pole `src` (`wiki` / `osm`) i `wd` (QID, gdy znany) – filtr w aplikacji przestanie zgadywać po nazwie.
2. Przenieść `d` (długość artykułu) jako `q` (0–255, jak waga w NTM1) – gotowy ranking.
3. Ustawić domyślne nazwy generyczne jako puste `n` + `k=krzyze`, a etykietę składać w aplikacji („Krzyż przydrożny” wg języka) – łatwiejsze grupowanie.
4. Dopisać do `raport.json` liczniki: wpisy bez `t`, bez `z`, nazwy powtórzone ≥5 – kontrola szumu przy każdej budowie.
