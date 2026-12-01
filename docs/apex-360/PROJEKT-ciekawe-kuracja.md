# Projekt: kuracja „Ciekawe” – z 52 tys. wpisów do krótkiej listy wyjątków (1.12.2026)
Status: TYLKO PROJEKT. Repo aplikacji bez zmian, nic nie commitowano. Uzupełnia `PROPOZYCJA-ciekawe-miejsca.md` i `ANALIZA-ciekawe-filtr.md`.

## 0. Czego nie wiem (wprost)
- Prawdziwego `ciekawe.json` nie ma w piaskownicy. Liczby użytkownika (52 558; 3 474 wiki; 49 084 OSM; Bieruń 26, Katowice 320, Pszczyna 45) przyjmuję za dane. Skala po kuracji poniżej to SZACUNEK; prawdziwą da skrypt (pkt 5).
- Sieć: ogólny internet zablokowany (proxy 403). Udał się jeden fakt: Komoot (support.komoot.com) – Highlights tworzy i ocenia społeczność, a przy oddaleniu mapy widać tylko najpopularniejsze; duplikaty są scalane; wpisy z wieloma ocenami negatywnymi/mało poleceń bywają ukrywane; formuły rankingu nie opisano. Calimoto/Kurviger/MotoRoute/OsmAnd/Wikidata: NIE sprawdzone w sieci, poniżej tylko wiedza z pamięci, oznaczona „(pamięć)”.
- Dziś plik ma tylko pola n, lat, lon, k, t, z (+ w w paczce). Generator ma w `miejsca.py` długość artykułu `d`, ale `apex-dodatki.py` ją gubi. Wikidata (sitelinks, heritage) nie jest w ogóle pobierana. Wpisy OSM mają `t=""`, więc o ich jakości dziś nic nie wiadomo – kuracja wymaga rozszerzenia generatora (pkt 6).

## 1. Wnioski z konkurencji (jak mierzą „ważne”)
- Komoot (zweryfikowane): popularność społeczności → widoczność przy oddaleniu; dedup; ukrywanie słabo ocenianych. Wniosek dla Apex: potrzebny odpowiednik „popularności” – bierzemy sitelinks Wikidata i długość artykułu jako zastępnik; własnych ocen jeszcze nie mamy (opcja: „Ukryj to miejsce” w aplikacji, lokalnie, a w przyszłości zbiorczo).
- Wikidata/Google „importance” (pamięć): proxy = liczba wersji językowych (sitelinks), długość artykułu, liczba wejść na stronę. Sitelinks jest tanie i dobrze koreluje z rangą (zamek w 20 językach vs wieś w 1).
- OsmAnd Wikipedia (z poprzedniej analizy): pokazuje wszystko z `wikipedia=` bez rankingu; sortuje po odległości – dokładnie ten problem, który ma Adrian.
- Calimoto/Kurviger (pamięć): trasy i „kręte drogi” są głównym produktem; POI to dodatek (widoki, przełęcze, stacje, jedzenie) i często pochodzą od użytkowników. Wniosek: dla motocyklisty ranking powinien premiować punkt przy krętej drodze.
- OSM-owe tagi „wyjątkowości” (pamięć, do sprawdzenia na pbf): `heritage=1..4` + `heritage:operator=nid` + numer w rejestrze NID (warianty tagu numeru różnią się: `ref:nid`, `ref:rejestr`, `ref:zabytek` – zmierzyć, który występuje), `wikidata=`, `wikipedia=`, `ele=`, `mountain_pass=yes`, `tourism=viewpoint`.

## 2. Kryteria „wyjątkowości” (pola → punkty)
Twarde odrzucenie przed punktacją: brak nazwy własnej; nazwa generyczna (krzyż przydrożny, kapliczka, pomnik, figura, obelisk, mogiła, atrakcja, ruiny, wieża, grota, źródło…) BEZ wpisu w rejestrze zabytków / wikidata / artykułu Wikipedii; `natural=peak` poniżej 600 m n.p.m.
Punkty (wagi startowe, do strojenia na prawdziwych danych; zapisane w `W` i `TYP` w skrypcie):
| Składnik | Pkt | Źródło pola |
|---|---|---|
| Typ: zamek/pałac/dwór 18, przełęcz 16, widok/wieża/latarnia 14, wodospad/jaskinia/skała/szczyt 12, muzeum 10, zabytek 6, atrakcja 4, krzyż 0 | 0–18 | `k` |
| Artykuł Wikipedii (`w`) | 20 | dziś |
| Opis ≥ 20 zn. | 8 | `t` dziś |
| Zdjęcie | 10 | `z` dziś (+P18/Commons – generator) |
| Długość artykułu (log, 40 kB = max) | 0–15 | `d` – generator ma, trzeba przenieść do pliku |
| Wersje językowe: 3·log2(1+n), max | 0–15 | `sl` – nowe, Wikidata |
| Rejestr zabytków: wpis z numerem 22; samo heritage:operator 12 | 12–22 | `her` – nowe z tagów OSM |
| Ma `wikidata` | 8 | `wd` |
| OSM description/inscription/image/commons | 4 | tagi |
| Wysokość przełęczy (ele/250, max 6); szczyt/wodospad ≥1000 m do 8 | 0–8 | `ele` |
| MOTO: kręta droga w 500 m (tylko widoki, przełęcze, przyroda) | 0–15 | `kr` – pkt 4 |
| Generyk bez rejestru/wiki | −40 | nazwa |
Próg: 30. Skutek zgodny z uwagą Adriana: sam artykuł Wikipedii (20+typ) NIE wystarcza – potrzebny jeszcze opis, zdjęcie, długi artykuł, wersje językowe albo zabytek. Czyli „bez opisu i zdjęcia” nie przechodzi, chyba że to wpis w rejestrze lub przełęcz/widok przy krętej drodze.

## 3. Reguła wyboru i sortowania
1. Punktacja → `punkty >= 30`.
2. Deduplikacja: ten sam punkt w 50 m, albo ta sama nazwa w 1 km → zostaje wyższy wynik; remis → wpis z Wikipedii (dziś co trzeci wpis OSM ma duplikat w 50 m).
3. Limit na komórkę siatki 10×10 km: max 10 wpisów (najwyższe punkty). W miastach (Katowice) to wycina gęstość; na wsi nie przeszkadza.
4. Zapis w paczce: tylko wpisy po kroku 3 w `ciekawe.json` (wyjątkowe, `s` = punkty 0–255), reszta idzie do „Miejsca” (pkt 7). Cel krajowy: kilkaset do ~1500.
5. Sortowanie na ekranie, w promieniu: `ranga = s − 1,2 · km` (mocne miejsce 20 km dalej wygrywa ze średnim 2 km obok; 1,2 pkt/km do strojenia). Pierwsze 15 widoczne. Bez losowości; remis → bliżej.
6. Zasięg: promień 30 km, w nim top 15. Gdy w 30 km są < 5 wpisów: komunikat „Najbliższe wyjątkowe miejsca: X (48 km), Y (63 km)” + „Pokaż więcej” (kolejne 15, potem poszerzenie promienia do 60 km i do całego kraju; poza zasięgiem lista nie jest pusta, bo pokazuje najbliższe 3).
7. „Pokaż więcej” = następne 15 w rankingu + przełącznik „Także zwykłe miejsca” (pkt 4).

## 4. Komponent motocyklowy
- Czemu: dla motocyklisty widok/przełęcz przy krętej drodze jest warty zajazdu, taki sam widok przy autostradzie – nie.
- Obliczenie w generatorze (Mac, osmium): dla każdego kandydata z grup widoki/przelecze/przyroda znajdź drogi (highway=primary..unclassified, nie motorway) w 500 m; krętość = 1 − (odległość w linii prostej / długość) liczona okienkiem 2 km wzdłuż drogi, normalizacja do 0–100 (wzór jak w Curvature Roads – pamięć; próg „kręta” ≈ 1.1 stosunek długości do cięciwy, do dostrojenia). Zapis `kr`. Premia do 15 pkt.
- Przełęcz z tagiem `mountain_pass=yes` na drodze utwardzonej (surface) +bonus; na szutrze 0 (NT1100 DCT, asfalt).
- Ulubione trasy: gdy użytkownik ma zapisane trasy/ślady, miejsce w 500 m od własnej przejechanej trasy dostaje +10 (liczone w aplikacji, nie w paczce; dane tylko lokalnie). To jedyny element „osobisty”; reszta jest wspólna dla wszystkich.
- Wzięte pod uwagę, odrzucone: stacje paliw i jedzenie – to zwykłe POI, nie „wyjątkowe”.

## 5. Ukrywanie braku opisu
- Domyślny ekran „Ciekawe”: tylko wpisy z paczki kuracji, a przy punktacji brak opisu i zdjęcia zwykle wyklucza (próg). Wyjątki bez opisu: rejestr zabytków, przełęcz/widok z `kr` wysokim – wyświetlane z linią „Zabytek wpisany do rejestru” albo „Przełęcz 612 m · kręta droga” złożoną z pól, nie „brak opisu”.
- Dwa poziomy: „Wyjątkowe” (opis ORAZ zdjęcie, albo rejestr) – domyślnie; „Wyjątkowe + bez zdjęcia” (reszta po progu) przy „Pokaż więcej”.
- Zwykłe POI (krzyże, kapliczki, ruiny bez nazw itd.) nie giną: zostają jako kategorie w „Miejsca” (bez opisu, bo tam nikt go nie oczekuje).
- Nigdy tekst „brak opisu” w wierszu.

## 6. Zmiany w generatorze (nic nie wykonane)
1. `apex-dodatki.py ciekawe()`: przenieść `d` i dodać `s` (punkty); pola `sl`, `wd`, `her`, `ele`, `kr`, `src`.
2. Wikidata: jedno zapytanie hurtowe (`wbgetentities` po QID z tagu `wikidata=` lub pageprops z pl.wikipedii: `pageprops=wikibase_item`) → sitelinks, P18 (zdjęcie), P1435 (heritage designation). Rozmiar: kilka tys. QID = kilkadziesiąt zapytań po 50.
3. `apex-paczka.sh`: rozszerzyć `osmium tags-filter` o viewpoint, mountain_pass, peak z ele, waterfall, cave_entrance, museum, castle/manor/palace, heritage=* (dziś tylko attraction/ruins/krzyż); wyłącznie z nazwą.
4. Raport: liczby po kuracji (wg grup, wg komórek, ucięte) w `raport.json`.
5. Rozdzielić pliki: `ciekawe.json` (kuracja, ok. 1000–1500 wpisów) i `miejsca-poi.json` (reszta, do „Miejsca”); aplikacja czyta oba.

## 7. Skrypt dla Maca
`/mnt/project-files/nt1100/navitel-t797/apex-360/ciekawe-kuracja-licz.py` (tylko odczyt wejścia).
`python3 ciekawe-kuracja-licz.py ciekawe.json [ciekawe-osm.jsonl] [--prog 30] [--komorka 10] [--limit 10] [--promien 20]`
Wypisuje: rozkład punktów, liczbę po progu/dedup/limicie (kraj), wpływ zmiany progu (20…50), tabelę Bieruń/Katowice/Pszczyna w promieniu 20 km, 15 TOP, 15 tuż pod progiem (20–30), top 5 dla każdej okolicy wg wzoru sortowania, z rozbiciem punktów na składniki. Bez `d`/`sl`/`her` na wejściu liczy zubożoną punktację (zastępnik długości = długość opisu); z `ciekawe-osm.jsonl` dolicza tagi OSM (heritage, wikidata, ele, przełęcze). `--test` = dane syntetyczne z samokontrolą (dedup, przełęcz kręta przechodzi, krzyże nie, odcina >80%). Test przeszedł; na prawdziwych danych NIE uruchamiano.
Uwaga: na samym dzisiejszym `ciekawe.json` wpis wiki z opisem i zdjęciem ma ok. 56–70 pkt, bez nich 26 (poniżej progu), więc dziś kuracja ≈ „wiki z opisem lub zdjęciem + zabytki z tagów”.

## 8. Spodziewana skala (SZACUNEK, nie pomiar)
- Wiki: 3 474 × (opis 30% ∪ zdjęcie 11%) ≈ 1 100–1 200 przejdzie próg na samych dzisiejszych polach; po dodaniu sitelinks/długości wyjdzie podobnie lub trochę mniej (~800–1 100) – ale ranking będzie sensowny.
- OSM: z 49 084 przejdą tylko wpisy z rejestru zabytków/wikidata/nazwą własną i typem (szacunek 300–900; zależy od tego, ile ma `heritage`/`wikidata` – tego dziś nie mierzono).
- Razem po dedup i limicie komórki: ok. 1 000–1 800 w kraju; bliżej celu ~1 500 po podniesieniu progu do 35–40.
- Promień 20–30 km: wsie ~3–10, aglomeracje (Katowice) po limicie komórek do kilkunastu–kilkudziesięciu (ekran pokazuje 15). Bieruń: dziś 26 wpisów w 6 km, 0 z opisem → po kuracji prawdopodobnie 0–2 w 6 km, ok. 10–25 w 20–30 km (Pszczyna, Oświęcim, Katowice, Tychy). To dokładnie ma sprawdzić skrypt.

## 9. Pytania do Adriana
1. Cel liczbowy: ~1 000 (ostro), ~1 500 (zalecane), więcej? Czy wolisz mniej w mieście, a więcej w górach?
2. Czy przełęcz i punkt widokowy BEZ opisu mogą być na liście, jeśli leżą przy krętej drodze (zalecam tak)?
3. Czy rejestr zabytków (kościół, dwór bez Wikipedii) to „wyjątkowe”? Zalecam tak, ale tylko te z numerem i nazwą własną; czy kościoły rejestrowe wpuścić, czy tylko zamki/pałace/dwory?
4. Promień domyślny 30 km i „15 sztuk” – ok? Co przy zerze w 30 km: „najbliższe 3 z odległością” (zalecam)?
5. Krzyże, kapliczki, ruiny: ukryć całkiem z „Ciekawe” i zostawić w „Miejsca”? (zalecam tak)
6. Czy mogę dodać do generatora zapytania do Wikidata (sieć na Macu, kilkadziesiąt zapytań na budowę)?
7. Czy punktacja ma uwzględniać Twoje własne ślady i trasy („blisko trasy, którą jeździsz”) – lokalnie na telefonie?
8. Czy chcesz przycisk „Ukryj to miejsce / nie jest ciekawe” (lokalna czarna lista, bez sieci)?
9. Jedna lista dla wszystkich, czy tryby „Moto / Zwiedzanie”? (zalecam jedną, z premią moto)
10. Zakres paczki: czy 52 558 to cała Polska, czy Śląsk + okolice? Od tego zależy wiarygodność liczb dla Zakopanego i Bieszczad.
