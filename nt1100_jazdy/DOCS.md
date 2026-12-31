## Zmiany w 1.8.10 – zabezpieczenia

- Biblioteki map są w dodatku, w nowej wersji (MapLibre 5.24.1 z poprawką bezpieczeństwa). Panel nie pobiera już programów z obcych stron.
  Same kafelki map, gdy nie masz własnych, dalej przychodzą z internetu.
- Po 20 różnych złych kluczach z jednego adresu w 10 minut dodatek robi dla niego 5 minut przerwy. Skrzynka i Apex, które wcześniej
  połączyły się z tego adresu, działają w tym czasie dalej. Urządzenie ze starym kluczem przerwy nie wywoła.
- Przy budowie dodatek pobiera najnowsze poprawki systemu.

## Zmiany w 1.8.9 – szyfrowane połączenie z Apex w domu

- Apex od 1.0.40 łączy się z dodatkiem w domowym Wi-Fi po szyfrowanym połączeniu i sprawdza najpierw, czy to na pewno Twój dodatek.
  W obcej sieci nie wyśle już klucza do przypadkowego urządzenia. Nic nie ustawiasz.
- Dochodzi port 18098. Zostaw ten numer bez zmian. Port 8098 działa jak dotąd (skrzynka i starsze wersje Apex).
- Kolejność: najpierw ta wersja dodatku, potem Apex 1.0.40. Bez niej Apex połączy się z dodatkiem tylko adresem z internetu (https).

## Zmiany w 1.8.8 – poprawka skrzynki

- W dodatku jest skrzynka 1.5.1. Wersji 1.5.0 kończyła się pamięć i skrzynka traciła Wi-Fi oraz Bluetooth.
- „Kod dla Apex” pojawia się w panelu także wtedy, gdy żadna jazda nie czeka na wysłanie: skrzynka podaje go przy pytaniu o nową wersję.
- Skrzynka z wersją 1.5.0 może nie mieć Wi-Fi i wtedy nie pobierze poprawki sama. Trzeba ją przestawić po kablu USB.

## Zmiany w 1.8.7 – kod skrzynki dla Apex

- Skrzynka 1.5.0 podaje sześciocyfrowy kod do połączenia tabletu. Widać go w panelu: karta „Skrzynka”, wiersz „Kod dla Apex”.
  Wpisujesz go raz w tablecie: Apex, Ustawienia, Łączność, „Połącz z modułem”.
- W dodatku jest skrzynka 1.5.0: sterowanie z Apex przez Bluetooth i liczenie największego przechyłu w zakręcie. Skrzynka pobierze ją
  sama w domowym Wi-Fi (z zapłonem albo z baterią co najmniej 50%). Gdy nowa wersja nie wstanie, sama wraca do poprzedniej.
- Kod pojawia się po pierwszym połączeniu skrzynki 1.5.0 z domowym Wi-Fi i zmienia się razem z kodem w skrzynce.

## Zmiany w 1.8.6 – miejsca do ominięcia działają na zakrętach

- Zakaz przejazdu (zamknięta droga, korek, „objazd najbliższych km”) działa także w środku łuku. Silnik GraphHopper 10
  po cichu pomijał takie zakazy, gdy droga między skrzyżowaniami była wygięta (np. autostrada na łuku).
- Zakaz na starcie albo na mecie nie kończy się już błędem ani przesunięciem startu na inną drogę. Trasa powstaje, a w odpowiedzi
  jest pole `zakaz_na_trasie` z liczbą miejsc, których nie dało się ominąć.
- Gdy zakaz leży na jedynej drodze, dodatek mówi „nie da się ominąć tego miejsca”, zamiast prowadzić przez zamknięcie.
- Sprawdzenie na prawdziwym silniku: `NT1100_GH_JAR=… python3 tests/zakazy_silnik.py`.

## Zmiany w 1.8.5 – odcinkowy pomiar w kierunku jazdy

- Trasy liczone przez dodatek biorą odcinek pomiaru prędkości tylko wtedy, gdy początek, a po nim koniec tej samej pary
  leżą na trasie. Wcześniej odcinek przeciwnego kierunku mógł zostać na trasie i pomiar liczył się do jej końca.

## Zapisane trasy v2 – R8.2 / 1.8.4 (kandydat, domyślnie wyłączone)

SavedRoute to świadomy zapis nazwy wskazującej DOKŁADNĄ, niezmienną rewizję artefaktu
(NTR1); nie jest artefaktem ani sesją jazdy. Zapis działa bez jazdy i bez instalacji trasy.
Włączenie wymaga jawnej konfiguracji `/data/apex-route-v2.json` (tryb 600; pole
`saved_routes_enabled: true` wymaga `enabled: true`) oraz prawa `routes:save` urządzenia
(`POST /api/nav/p1/device/save-grant`, tylko właściciel: ingress + owner secret). Capability
`saved_route_v1` jest ogłaszana wyłącznie uwierzytelnionemu, uprawnionemu urządzeniu
(GET `/api/nav/v2/identity`, ping z Bearer), nigdy w anonimowym pingu legacy.

Endpointy urządzenia (HTTPS, Bearer): `PUT /api/nav/v2/saved-route/{intent_id}` (201/200,
idempotencja po SHA surowego ciała; `request_id` = UUIDv3 z `intent_id`; 422 `blob_unknown`
nie zużywa `request_id` – zarejestruj blob i powtórz to samo ciało), `GET .../saved-routes`
(keyset, `limit` ≤ 100, `include_archived=1`), `GET .../saved-route/{id}/blob` (tylko własne),
`POST .../update` i `POST .../archive` (CAS `expected_meta_version`). Brak fizycznego
usuwania; archiwum nie zmienia archiwum trasy ani artefaktu; zapis zawsze wskazuje starą
rewizję, dopóki użytkownik jawnie jej nie zmieni.

Właściciel (`/api/nav/p1/`): `saved-route/{id}/update|archive|deliver`, `saved-route/{id}/blob`,
`library` (schema 2: `rows` z kluczami `legacy:`, `v2-owner:`, `v2-saved:`; deduplikacja
wyłącznie dokładnych `legacy_links` o równej wersji i SHA bloba), `library/test`.
ONLINE: `device/issue-test` (etykieta 1-40 znaków, nowe urządzenie profilu `test`, token
pokazany raz; powtórzenie zwraca `token_already_issued`), `device/rotate-test`,
`device/revoke`. Profil `test` nie ma powiązania z legacy, nie wpływa na limit urządzeń
i nie widzi ani nie otrzymuje normalnych tras; kandydaci i ruch są dla niego odrzucane (403).

## Biblioteka tras – R8.1 / 1.8.4 (kandydat)

Panel Nawigacja → Moje trasy korzysta z dodatkowej projekcji `library` odpowiedzi
`GET /api/nav/routes`; pole `routes` pozostaje bez zmian dla starszych klientów
(z wyjątkiem opcjonalnych metadanych indeksu). Sekcje: świadomie zapisane,
powiązane z jazdą/przesyłką (także zachowane nieaktywne referencje), starsze
do przejrzenia, techniczne i archiwum. Brak lub stara wartość false pola `zapisana`
nie jest zgodą na usunięcie. `POST /api/nav/library/archive` wymaga `id`, `version`,
`archived` i zmienia jedynie metadane indeksu legacy; nie usuwa JSON/NTR ani nie
zmienia archiwum v2. Próba ukrycia powiązanej trasy zwraca konflikt.
R8.1: stary `POST /api/nav/delete` nie usuwa fizycznie plików (409 dla
istniejącej trasy, 400 dla złego ID, 404 dla nieznanej). To celowa czasowa
zmiana kompatybilności do audytu referencji/retencji. W historii bieżących
tras zachowujemy pliki; sama historia nie kwalifikuje do sekcji W użyciu.
Lista `routes` w ping ekranu/Apex pokazuje bieżącą trasę i niezarchiwizowane
świadomie zapisane trasy; starsze niejednoznaczne pozostają w panelu Do przejrzenia.
`version` w archiwizacji identyfikuje rewizję danych, nie wersję akcji archiwizacji.

Identyczna ponowiona transmisja `/api/nav/jazda/trasa` tego samego urządzenia
i aktualnej sesji legacy używa istniejącego ID tylko po zgodności odcisku
pełnej przesłanej linii/nazwy/źródła oraz zgodności JSON/NTR. Zmieniona linia
pozostaje osobnym artefaktem. Brak globalnej deduplikacji, brak kasowania, brak
automatycznej migracji i retencji. Biblioteka v2 nadal ma osobną autoryzację
i interfejs `/p1-library`; R8 nie zmienia kontraktu wire ani NTR1.

# NT1100 Jazdy

Jazdy ze skrzynki telemetrycznej NT1100 w Home Assistant: panel „NT1100 Jazdy” w menu bocznym
(także w aplikacji HA; strona skrzynki ma tylko listę jazd i jej ustawienia), urządzenie **NT1100**
z encjami (MQTT), pogoda na trasie, przebieg i serwis oraz powiadomienie po każdej jeździe.

- Pliki jazd: folder `share/nt1100/rides` (Samba: udział „share”), razem z kopią
  surowego zapisu (`.mtl`), raportem skrzynki (`.rep`) i pogodą (`.wx`).
- Skrzynka wysyła na port 8098 (w domu: `http://IP-HA:8098`, w trasie przez Cloudflare).
  Bez poprawnego klucza nic nie zostanie przyjęte.
- Klucz i adresy do wpisania w skrzynce: zakładka **Ustawienia** w panelu dodatku.
- Zdarzenie `nt1100_nowa_jazda` (z podsumowaniem i problemami jazdy) do własnych automatyzacji.

## Przed wyjazdem, w trasie, po powrocie, gdy coś padnie

**Przed wyjazdem (w domu, w Wi-Fi)**
1. Panel → Motocykl → „Wersje oprogramowania”: wszystkie kropki zielone (dodatek, skrzynka, ekran).
2. Trasy → zaplanuj i „Wyślij na ekran”; ekran pobiera trasę i mapę w domowym Wi-Fi.
3. Bateria ekranu (NP-F) naładowana; iPhone połączony z ekranem (Bluetooth).
4. Zapas na wszelki wypadek: w OsmAnd na iPhonie pobrana mapa Polski, a trasa jako GPX („🚗 Jadę (OsmAnd)” albo link z powiadomienia).

**W trasie**
- Bez internetu ekran prowadzi wgraną trasą, pokazuje limity, fotoradary i stacje z mapy na karcie,
  wraca na trasę z bliska i prowadzi „Do domu” po przejechanej drodze.
- Nowa trasa, objazd z domu, korki, ceny paliw i pogoda na bieżąco – tylko z hotspotem iPhone'a
  (w ustawieniach ekranu wpisany hotspot i adres spoza domu).
  iPhone: Ustawienia → Osobisty hotspot → **„Maksymalna zgodność” włączone** (ekran słyszy tylko 2,4 GHz;
  bez tego iPhone 16e nadaje w 5 GHz i ekran się nie łączy – sprawdzone 8.11.2026).
- Skrzynka zapisuje jazdę na kartę; wyśle ją przez hotspot albo po powrocie do domu.

**Po powrocie**
- Jazdy przychodzą same po wjeździe w domowe Wi-Fi; powiadomienie po jeździe w telefonie.
- Ekran w domu sam pobiera nowsze oprogramowanie i mapę (przy ładowaniu).

**Gdy coś padnie**

| Co | Co się dzieje | Co zrobić |
|---|---|---|
| Brak internetu w trasie | ekran prowadzi wgraną trasą; nowej trasy nie policzy | jedź wgraną trasą albo przełącz na OsmAnd |
| Brak prądu albo internetu w domu | planer i odbiór jazd czekają; motocykl jedzie normalnie | nic – skrzynka wyśle zaległe jazdy sama |
| Padnie zasilanie motocykla | ekran działa na baterii; skrzynka kończy zapis | ładuj baterię ekranu przed wyjazdem |
| Awaria ekranu | brak nawigacji na kierownicy | OsmAnd na iPhonie z GPX trasy |
| Awaria skrzynki | ekran prowadzi na własnym GPS; jazda się nie zapisze | po powrocie sprawdź kartę skrzynki |
| Planer nie liczy tras | silnik tras w domu wyłączony albo w przebudowie | Motocykl → „Ekran i mapa” pokazuje powód; ekran ma ostatnią mapę |
| Zginął ekran | na ekranie jest klucz do dodatku | Ustawienia → Połączenie ze skrzynką i ekranem → **Nowy klucz ekranu** i zaznacz „Ekran tylko z własnym kluczem”; skrzynka działa dalej |

Więcej objawów i przyczyn: `docs/problemy.md` w repozytorium.

## Budżet połączeń ruchu (1.8.3, tryb zarządzany – opcjonalny)

Bez zmian nic się nie dzieje: dopóki nie ma pliku `traffic_budget.json` w prywatnym folderze danych dodatku (`/data`),
korki działają jak dotąd (sam licznik). Gdy właściciel założy ten plik, każda próba zapytania do TomTom/HERE
(kawałek trasy, ponowienie; nie odpowiedź z pamięci podręcznej) najpierw rezerwuje miejsce w jednej bazie `traffic_budget.db`.
Limity są **wyłącznie z tego pliku** (żadnych kwot domyślnych), np.
`{"tomtom": {"account": "konto-a", "monthly": N, "daily": N, "incidents_monthly": N}, "here": {"account": "konto-b", "monthly": N}}`
(N wpisuje właściciel po sprawdzeniu umowy z dostawcą; doby i miesiące w UTC).
Brak polityki lub bazy, uszkodzenie, zmiana polityki, cofnięcie zegara albo wyczerpany limit = zero połączeń do tego dostawcy;
drugi dostawca działa dalej, a odpowiedź ma `partial: true` (to nie jest „brak korków”). Baza nie powstaje sama:
pierwszy raz zakłada ją jawnie właściciel (`python3 -c "import nav; nav.traffic_budget_init('/data')"` w katalogu `/app`),
zerowy start jest poprawny tylko przed pierwszym użyciem okresu rozliczeniowego. W trybie zarządzanym Stacja nie dostaje
kluczy TomTom/HERE z dodatku. Ważne: nie ustawiaj tych samych kluczy w Stacji/aplikacji (osobne liczniki dla tego samego konta).

## „Najszybciej”: kara za dystans 30 s/km (1.8.2)
Decyzja Adriana 30.11 po pomiarze (Bieruń→Wrocław/Łódź): przy 70 s/km silnik wybierał trasy krótsze o 14–18 km, ale wolniejsze o 10–18 min. Teraz `distance_influence` dla „szybko” to 30 (`nav.DI_SZYBKO`, ten sam w `graf.py`, `silnik-tras/siec.py` i w rdzeniu telefonu/ekranu). „Kręto” i „Bardzo kręto” bez zmian (ok. 31). Sieć skrótów na karcie ekranu (`siec.py`) liczy teraz tak samo, więc wymaga przebudowy mapy, żeby ekran zgadzał się z dodatkiem.

## Wariant „Lekko” wycofany (1.8.1)
Decyzja Adriana 30.11: zostają **Najszybciej, Kręto, Bardzo kręto**. Pomiar na trasach z Bierunia pokazał, że „Lekko” nie było bardziej kręte niż „Najszybciej” (46 vs 50, 12 vs 14, 59 vs 55 °/km), a różniła je głównie niższa kara za dystans. Zgodność wsteczna: starsze Apex, zapisane trasy i ustawienia mogą jeszcze przysyłać `lekko` (wariant, odcinki, `default_variant`, suwaki `curvy.lekko`); dodatek traktuje to jako `szybko` (`nav.vnorm`), suwaki `lekko` ignoruje. `POST /api/nav/loop`: bez podanych charakterów liczy `kręto` i `bardzo`, a `lekko` w `variants` jest pomijane. Kod 2 w pliku trasy NTR1 zostaje zarezerwowany. Kary za dystans (`distance_influence`) bez zmian.

## Zmiany w 1.8.0 (trasa do wybranego urządzenia, zgłaszanie jazdy)

Zasada: o trasie decyduje Apex, dodatek pomaga i proponuje. Jedno pole „bieżąca trasa” przestało służyć do wszystkiego.

- **Wyślij do urządzenia.** Każdy tablet i telefon z Apex zgłasza się dodatkowi pod swoją nazwą. W planerze „Wyślij” pyta, do którego
  urządzenia (przy jednym nie pyta). Trasa trafia tylko tam, pojawia się raz, a planer pokazuje: czeka na odbiór, odebrana, pominięta.
- **Jazda.** Apex zgłasza, którą trasą jedzie, wysyła nową linię po przeliczeniu u siebie i zgłasza koniec. Po 10 minutach ciszy dodatek
  sam przestaje pilnować. Dwa urządzenia to dwie osobne jazdy.
- Starsze wersje Apex i ekran 5" działają jak dotąd (pole `route` w `ping`).

Dla programu (klucz ekranu, nie klucz kolegi): `ping?dev=<id>&dn=<nazwa>` zwraca `przesylki: true` i `przesylka` ({id, version, name, km}
albo null); `POST /api/nav/przesylka` {dev, id, stan: odebrana|pominieta}; `POST /api/nav/jazda` {dev, id, zrodlo, lat, lon} zwraca
`znana`, a {dev, stan: "koniec"} kończy jazdę; `POST /api/nav/jazda/trasa` {dev, name, pts: [[lat, lon], …]} przyjmuje linię z Apex
(do 20 000 punktów) i zwraca jej `id`. Planer: `send` i `current` z polem `to` (id urządzenia); lista urządzeń w `routes.devices`.

## Zmiany w 1.7.10

- Apex liczy **pętlę** najpierw w dodatku (czas albo dystans, kierunek, kilka charakterów naraz: kręto i bardzo kręto, z ustawieniami unikania dróg); telefon liczy sam dopiero, gdy dodatku nie ma. Nowy adres `POST /api/nav/loop` (klucz ekranu).
- Podglądy wariantów w „Zmień trasę” (Apex) też liczy najpierw dodatek: `POST /api/nav/goto` z `"preview":true` zapisuje trasę, ale nie robi z niej bieżącej, bez pogody i bez wpisu do ostatnich miejsc.
- `POST /api/nav/goto` przyjmuje też `legs` (wariant każdego odcinka, np. szybko, potem kręto: trasa „Mój plan”) i `blocks` (miejsca do ominięcia, np. zdarzenia na drodze; koło 60 m zakazane).

## Zmiany w 1.7.9

- Trasa z ekranu i z Apexa może mieć do **8 punktów po drodze** (było 3). Starsza wersja dodatku po cichu ucinała dalsze punkty, więc przed użyciem zaktualizuj dodatek.

## Zmiany w 1.7.8

- Drugie źródło korków: **HERE** (darmowy plan Limited, bez karty). Klucz wpisujesz w Ustawieniach nawigacji (Połączenie → Klucz HERE).
  Zdarzenia i zamknięcia dróg są pytane w TomTom i HERE naraz, a wynik jest łączony (jedno zdarzenie na miejsce). Gdy jedno źródło
  nie odpowie, zostaje drugie. „Szybciej” i objazd korka w aucie działają też z samym kluczem HERE.
- Licznik zapytań o korki z dodatku w tym miesiącu (TomTom, HERE) w Ustawieniach nawigacji. Stacja Apex pobiera z dodatku klucz HERE, klucz Google Places (ceny paliw) i licznik.

## Zmiany w 1.7.7
- Numer podniesiony, bo trasa `GET /api/nav/apex-para` (adres spoza domu i klucz TomTom dla Stacji, tylko LAN) weszła do dodatku po zbudowaniu pierwszej wersji 1.7.6; HA nie widział jej jako nowej, więc Stacja pisała „Dodatek za stary”. Treść jak 1.7.6 + ta trasa.

## Zmiany w 1.7.6
- Brama i garaż z ekranu (Apex, ekran 5") wstrzymane: `/api/nav/dom` odpowiada 403. Klucz ekranu trafia też do kolegów
  przez kod QR, więc sterowanie domem wróci z osobną autoryzacją.
- Stacja Apex sama pobiera z dodatku adres spoza domu (`adres_spoza_domu`) i klucz TomTom (`GET /api/nav/apex-para`,
  klucz ekranu, tylko z sieci domowej – przez Cloudflare odpowiedź 403).

## Zmiany w 1.7.5

Pole „Dokąd jedziesz?” nad mapą jest tylko do wybrania celu: znika, gdy start i cel są już wybrane, oraz w częściach Po drodze i Opcje (nie zasłania wtedy dymków miejsc).

## Zmiany w 1.7.4

Na telefonie wejście w „Po drodze” rozsuwa panel na prawie całą wysokość, żeby lista miejsc była widoczna. Na telefonie przy przewijaniu panelu Tras przyklejone są tylko Dokąd, Po drodze, Opcje (i rodzaje miejsc); karty Planuj, Moje trasy, W trasie się przewijają, bo zabierały jedną trzecią wysokości panelu. Na komputerze bez zmian.

## Zmiany w 1.7.3

Dymek miejsca na mapie otwiera się w widocznej części mapy: poza panelem Tras (komputer: z lewej, telefon: od dołu) i paskiem „Dokąd jedziesz?”. Przyklejone przyciski na górze panelu nie prześwitują już listą.

## Zmiany w 1.7.2

Przy przewijaniu panelu Tras na górze zostają przyciski kart (Planuj, Moje trasy, W trasie), części (Dokąd, Po drodze, Opcje) oraz
nagłówek i rodzaje miejsc w „Po drodze” (stacje, jedzenie, ciekawe…). Przewija się tylko lista.

## Zmiany w 1.7.1

Lista „Po drodze” (i lista w zakładce „W trasie”) nie ma już stałej wysokości 340 px: zajmuje tyle miejsca, ile ma panel, a panel przewija się cały.

## Zmiany w 1.7.0 (Trasy w trzech kartach)

Karta „Planuj” ma trzy części: **Dokąd** (start, cel, pętla, wynik i wysłanie na ekran), **Po drodze** (ciekawe miejsca, stacje,
jedzenie wzdłuż policzonej trasy oraz punkty na mapie) i **Opcje** (rodzaje trasy, omijanie, nazwa, GPX).

## Zmiany w 1.6.4

Dodatek odświeża paczkę ciekawych miejsc co 5 minut (było 6 godzin), więc po „Pobierz ciekawe miejsca teraz” zdjęcia i opisy
pojawiają się od razu, bez restartu dodatku.

## Zmiany w 1.6.3 (zdjęcia ciekawych miejsc)

Ciekawe miejsca mają miniaturę zdjęcia z Wikipedii (jeśli artykuł ją ma). Zdjęcie ładuje się z internetu przy
wyświetlaniu, paczka zawiera tylko adres. Żeby zdjęcia się pojawiły, trzeba raz pobrać paczkę jeszcze raz
(strona serwera map → „Pobierz ciekawe miejsca teraz”). Na ekranie Tab5 zdjęć nie będzie.

## Zmiany w 1.6.2 (ciekawe miejsca przy trasie)

W „Po drodze” jest nowa kategoria **Ciekawe**: zamki, muzea, punkty widokowe i zabytki, które mają artykuł w polskiej
Wikipedii, do 5 km od trasy, z krótkim opisem i odnośnikiem. Dane to paczka „Ciekawe miejsca” z serwera map
(strona `http://ADRES-KONTENERA:8988/info` → Paczki → „Chcę ciekawe miejsca” → „Pobierz ciekawe miejsca teraz”).
Bez paczki kategoria pokazuje, jak ją włączyć. Na ekran Tab5 paczka jeszcze nie trafia (wymaga nowej wersji ekranu).

## Zmiany w 1.6.1 (dziennik ekranu do odczytu)
- Dopisek do kopii dzienników z karty ekranu: `GET /api/nav/dziennik-ekranu` (z kluczem ekranu) podaje listę plików, a z `?plik=awarie.txt&kb=64` ogon wybranego pliku. Dzięki temu dziennik z jazdy da się odczytać bez wyjmowania karty.

## Zmiany w 1.6.0 (przebieg z Pojazdów, Telegram)
- **Jedno źródło przebiegu.** Gdy dodatek Pojazdy ma nowszy ręczny odczyt licznika NT1100 (z tankowania, kosztu albo wpisany w Pojazdach) niż ten wpisany tutaj, przebieg liczy się od niego plus jazdy zapisane później. Dzięki temu nie wpisujesz licznika dwa razy, a liczniki serwisowe (olej, łańcuch, przegląd) działają od razu. Wymaga Pojazdów 1.6.0.
- **Telegram.** Nowa opcja dodatku „Telegram - numer czatu” (Konfiguracja dodatku; numer nie trafia do repozytorium). Idą tam: podsumowanie po jeździe, przypomnienie o serwisie i ostrzeżenie o baterii skrzynki.
- **Zimowy alarm baterii.** Skrzynka zgłasza swój poziom baterii; przy ≤ 30 % przychodzi jedno ostrzeżenie (podłącz prostownik albo naładuj skrzynkę), ponownie uzbraja się po przekroczeniu 40 %. Skrzynka nie mierzy napięcia akumulatora motocykla, więc to alarm baterii samej skrzynki.

## Zmiany w 1.5.51 (odczyt jazd dla Kroniki jazd)
Inne programy w domu (Kronika jazd, która robi filmy z nagrań GoPro) mogą odczytać jazdy na porcie 8098, z tym samym kluczem co skrzynka (nagłówek `X-Klucz`): lista jazd `/api/odczyt/rides`, trasa co sekundę `/api/odczyt/rides/<numer>/trk` (JSON: `[lat, lon, przechył, prędkość, wysokość, czas]`) i sygnały 10 na sekundę `/api/odczyt/rides/<numer>/sig` (CSV, 404 dla starszych jazd). Tylko odczyt: nic nie zmienia w jazdach, bez klucza odpowiedź 401.

## Zmiany w 1.5.50 (ekran 5" 2.11.0: inne trasy kilka naraz)
- „Inna trasa” na ekranie pyta teraz o wszystkie inne drogi jednym pytaniem (`/api/nav/alts`): szybciej z korkami, inną drogą, bardziej i mniej kręto (auto: tylko dwie pierwsze). Dodatek odrzuca trasy prawie takie same jak obecna (85 % wspólnej drogi lub więcej) i odsyła najwyżej trzy, każdą z uproszczonym kształtem, żeby ekran narysował je razem z dymkami „±min”.
- Pogoda dla każdej trasy ekranu: trasa policzona na samym ekranie (bez GPS na starcie, z punktem po drodze, po zmianie „omijaj”) nie miała prognozy. Ekran wysyła teraz jej punkty z czasem przejazdu (`/api/nav/wx`), a dodatek odsyła prognozę co około 30 minut jazdy, tak samo jak dla tras planowanych w dodatku.
- Spójność z ekranem: „Jedź do” z ekranu przesyła teraz także punkty po drodze, wybrany start i siły unikania (1 do 5 dla autostrad, płatnych, gruntowych i szutrowych). Dodatek liczy z nimi tę samą trasę co ekran (te same mnożniki co na ekranie; autostrady na 5 to zakaz), a objazd i „Inna trasa” trzymają te same siły. Wcześniej przy punkcie po drodze albo zmienionej sile ekran liczył sam i trasa nie miała korków ani pełnej prognozy. Dodatek zgłasza ekranowi, że to umie (`api: 2`), więc ekran ze starszym dodatkiem działa po staremu.
- Żadna z tych tras nie staje się bieżąca, dopóki kierowca nie dotknie „Jedź tą”. Stary sposób (`/api/nav/alt`, jedno pytanie na jeden sposób) działa dalej dla starszych wersji ekranu.

## Zmiany w 1.5.49 (sygnały jazdy do montażu filmów)

Dodatek przyjmuje i przechowuje nowy plik jazdy `.sig` (10 próbek na sekundę: czas, obroty, gaz, bieg, przechył, prędkość, przyspieszenia) ze skrzynki w wersji z jego zapisem. Pobranie: `/api/rides/<numer>/sig` (CSV: `t_ms,unix_ms,rpm,throttle,gear,lean_deg,speed_kmh,long_g,lat_g,sw`). Jazdy starsze go nie mają (404), `.trk` bez zmian.

## Zmiany w 1.5.48 (mapa 8, jedna pełna przebudowa kontenera)

- Mapa 8 na ekran: sygnalizacja świetlna (skrzyżowania i przejścia ze światłami) i parkingi z OSM; parkingi także w spisie miejsc.
- Silnik tras w kontenerze: ustawienia z repozytorium (tryb LM i bezpiecznik zapytania z 1.5.46, wysokości SRTM w grafie)
  wchodzą przy budowie grafu. Gdy nowy graf się nie uda, wraca poprzedni graf z poprzednimi ustawieniami.
- `WYMUS=1 aktualizuj.sh` robi pełną przebudowę także wtedy, gdy dane OSM się nie zmieniły.

## Zmiany w 1.5.47 (mapa 7, ekran 5" 2.8.0)
- Mapa na ekran w wersji 7: kontener dokłada sieci przeskoków (pliki `sa_`, `sb_`, `sk_`, `s0_` *.nto, ok. 31 MB na Polskę). Ekran 2.8.0 liczy po nich długie trasy offline (np. 500 km) bez wczytywania całego grafu do pamięci. Kontener przebuduje mapę sam przy najbliższym sprawdzeniu.
- Dodatek przekazuje te pliki na kartę ekranu razem z resztą mapy (część `siec` manifestu).

## Zmiany w 1.5.46 (ekran 5" 2.7.0)
- „Inna trasa” z ekranu z internetem pyta dodatek: bardziej kręto, mniej kręto, szybciej (z korkami TomToma) albo inną drogą (alternatywa silnika tras). Ekran pokazuje porównanie z obecną trasą (km, minuty, korki, zamknięcia); nowa trasa staje się bieżąca dopiero po „Jedź”.
- Zamknięte drogi z TomToma (ten sam klucz co korki) są pokazywane zawsze, także bez opóźnienia, i pierwsze na liście.
- Eksport GPX dla BMW ma punkty kształtu (300 m za skrętem na inną drogę, nie gęściej niż co 8 km), żeby nawigacja kolegi przeliczając trasę jechała tą samą drogą. Nasz odczyt GPX ich nie traktuje jak przystanków.
- Kopia z ekranu: dom zapisany na ekranie, oceny jazd i dzienniki z karty ekranu trafiają do dodatku (`nawigacja/kopia-ekranu.json`, `nawigacja/dziennik-ekranu/`).
- Pogoda w miejscu ekranu (teraz i 4 kolejne godziny) w odpowiedzi na ping, do pustego panelu bez trasy. Ping nie czeka na prognozę: pierwsza przychodzi przy następnym pingu (pamiętana 15 min).
- Kontener silnika tras ma skrypt `pomiar_mapy.py` (przychodzi sam z aktualizacją skryptów): liczy fotoradary, odcinkowe pomiary i znaki z pasami ruchu w mapie ekranu; z plikiem oficjalnej listy (`--oficjalne lista.csv`, „lat;lon;rodzaj”) podaje, ile z nich mapa ma.
- Silnik tras: każde zapytanie ma limit 20 s; po nim ekran liczy trasę sam z mapy na karcie. Przy nowej instalacji silnika (lub pełnej przebudowie grafu) włącza się tryb LM, szybszy dla tras krętych.

## Zmiany w 1.5.45
- Mapa na ekran 5": ekran wysyła dodatkowi listę plików ze swojej karty, a dodatek odpowiada, co dociągnąć i co usunąć (najbliższe pozycji ekranu najpierw). Ekran sam niczego nie porównuje (od ekranu 2.6.4).
- Mapy nigdy nie cofamy: gdy na karcie jest nowsza mapa niż w dodatku, dodatek nic nie wysyła i sam pobiera nowszą mapę z kontenera (najwyżej raz na godzinę).

## Zmiany w 1.5.44
- Numer wersji na dole strony jest brany z wersji dodatku (wcześniej był wpisany na sztywno i pokazywał 1.5.41).

## Zmiany w 1.5.43
- Paczka ZIP zrobiona przed 1.5.42 (stary układ `mapa/`) nie jest już podawana: dodatek robi ją od nowa w układzie `m6`.

## Zmiany w 1.5.42 (ekran 5" 2.5.0)
- Paczka ZIP mapy na kartę ma nowy układ: folder `m6` z podfolderami (np. `m6/c/500/c_500_199.ntt`), po kilkadziesiąt plików w folderze. Mapa 6 ma ponad 26 tys. plików; w jednym folderze karta szukała każdego pliku do 2,5 s, ekran się ciął i restartował. Ekran od 2.5.0 czyta tylko `m6`; stary folder `mapa` można z karty skasować.
- Fotoradary zwykłe nie są już liczone jako odcinkowe (po przebudowie mapy w kontenerze).

## Zmiany w 1.5.41 (ekran 2.3.2)
- W dodatku jest ekran 2.3.2: Menu → „Aktualizuj 2.3.2” pobiera go przez Wi-Fi albo hotspot. Nowe: podgląd trasy przed startem (mapa, miejscowości, przystanki), ustawienia wpisywane na samym ekranie (Menu → Ustawienia), w Menu stan modułu GPS („moduł milczy” albo liczba satelitów), w „Jedź do…” przycisk Ulubione z pełną listą i wybór startu (GPS, ostatnia pozycja albo dowolny adres – także bez GPS).
- GPX dla BMW: w „Zapisanych trasach” pozycja „GPX dla BMW (Connected)” zapisuje trasę w układzie aplikacji BMW Motorrad Connected (punkty start, po drodze, cel; krętość i omijanie; cały ślad drogi), do wczytania w nawigacji BMW.
- Wczytanie pliku GPX z aplikacji BMW: punkty z trasy BMW stają się punktami po drodze, a jej krętość i omijanie (płatne, gruntowe, autostrady, promy) przechodzą na trasę.
- Mapa 6 w całości na ekran: dodatek pobiera z kontenera i podaje ekranowi także warstwy z oddali (l1–l4), znaki (pasy, kierunki) i wysokości; ekran 2.3.0 pobiera najpierw spisy adresów i warstwy, potem kwadraty od najbliższego, wznawia przerwane pobieranie i pomija pliki, które już ma.
- Ping ekranu 5" niesie ustawienia planisty i ulubione; ekran trzyma je na karcie do „Jedź do…” bez internetu.

## Zmiany w 1.5.40 (ekran 2.2.1)
- Ekran Tab5 pokazuje na pasku u góry ikonę serwera: zielona = silnik tras liczy trasy (korki, alternatywy z serwera), pomarańczowa = dodatek odpowiada, silnik nie (np. w nocy w czasie przebudowy mapy), szara = brak połączenia, trasy liczy ekran z karty. Dodatek sprawdza silnik w tle najwyżej raz na minutę.

## Zmiany w 1.5.39
- Formularz trasy: strzałki w górę i w dół przy każdym przystanku zamieniają go z sąsiednim (trasa liczy się od nowa).
- Karta „Trwa jazda w OsmAnd” wyjaśnia, że nowa trasa nie zastąpi trwającej jazdy, i ma przycisk „Zakończ jazdę”.

## Zmiany w 1.5.38 (skrzynka 1.4.7)

- **Postój w domu**: skrzynka na biurku rozpoznaje postój także wtedy, gdy GPS w budynku „skacze” (0–4 km/h),
  jeśli przez minutę się nie rusza (czujnik ruchu). Strona skrzynki otwiera się sama po 2–3 minutach, a z nią sprawdzanie aktualizacji.
- **Test auta bez dotyku**: na stronie skrzynki, zakładka Stan, przycisk „Test auta (osobny profil)”. Nie trzeba otwierać obudowy.

## Zmiany w 1.5.37 (kłódka i pełny ekran na mapach jazd)
- Mapy w jeździe, w całym wyjeździe i mapa wszystkich tras mają te same przyciski co mapa Tras: 🔒 kłódka (na telefonie
  domyślnie zamknięta: jeden palec przewija stronę, mapę powiększasz dwoma palcami), ⤢ cała trasa, ⛶ pełny ekran mapy.

## Zmiany w 1.5.36 (skrzynka 1.4.6: jednorazowy test auta)

- Skrzynka dostaje wersję **1.4.6**. Dla motocykla nic się nie zmienia. W ekranie skanu jest nowy przycisk
  **„Test auta (osobny profil)”**: to jednorazowy sprawdzian, co pokazuje złącze diagnostyczne samochodu.
- W profilu auto skrzynka nie nagrywa jazd, nie uczy się kalibracji, niczego nie wysyła i nie zmienia ustawień
  motocykla. Pliki trafiają tylko do folderu `/auto` na karcie i nie pojawiają się w dodatku.
- Domyślnie skrzynka tylko słucha (nic nie nadaje). Zapytania OBD2 są pod osobnym przyciskiem i wymagają potwierdzenia.
- Powrót do motocykla: przycisk „Wróć do motocykla”, a skrzynka wraca też sama po 10 uruchomieniach.

## Zmiany w 1.5.35 (porządki i osobny klucz ekranu)

- **Osobny klucz ekranu**: Ustawienia → Połączenie ze skrzynką i ekranem pokazuje „Klucz ekranu”, przycisk
  „Nowy klucz ekranu” (stary przestaje działać od razu) i „Ekran tylko z własnym kluczem”. Dopóki tego nie
  zaznaczysz, ekran wchodzi też starym kluczem skrzynki, więc nic nie trzeba zmieniać od razu.
- Oprogramowania ekranu 2,8" w dodatku już nie ma (zszedł z motocykla); karta wersji porównuje tylko ekran 5".
- Nowa sekcja „Przed wyjazdem, w trasie, po powrocie, gdy coś padnie” (wyżej).

## Układ panelu (od 1.5.0)

Cztery zakładki na dole ekranu:

- **Jazdy**: lista jazd i **Statystyki** (przełącznik u góry).
- **Trasy**: mapa na cały ekran z wysuwanym panelem (pociągnij uchwyt albo stuknij go:
  pół ekranu → cały → sama mapa). Nad mapą pole „Dokąd jedziesz?”, w panelu trzy zakładki:
  **Planuj** (Start i Cel jak w nawigacji), **Moje trasy**, **W trasie**. Gdy motocykl jedzie albo stoi
  ponad 2 km od domu, u góry pasek „W trasie”.
- **Motocykl**: na górze cztery kafle (przebieg, najbliższy serwis, skrzynka, ekran), niżej stan skrzynki, ekranu i silnika tras, przebieg i serwis, parking, skan,
  wersje oprogramowania.
- **Ustawienia**: wszystkie ustawienia w zwijanych grupach, razem z ustawieniami nawigacji.

**Mapa** w panelu jest wektorowa, w barwach dodatku (ciemna albo jasna według motywu panelu), z cieniowaniem
gór oraz szczytami i przełęczami. Gdy silnik tras w kontenerze zbudował własne kafelki, mapa
pochodzi w całości z domu (przez dodatek); wcześniej korzysta z OpenFreeMap, a bez internetu
dla przeglądarki ze zwykłej mapy OpenStreetMap.

## Zmiany w 1.5.34 (ceny paliw w panelu)
- Na mapie w panelu (warstwa „Stacje”) i na liście „Po drodze” stacje paliw pokazują cenę Pb95 z Google (ten sam klucz co dla ekranu, w Ustawieniach nawigacji). Cena pojawia się w dymku stacji po kliknięciu, a na liście przy pierwszych sześciu stacjach. Pamięć ceny to 1 godzina, więc kolejne podglądy nie kosztują zapytań. Bez klucza lub bez ceny stacja wygląda jak dotąd.
- W Ustawieniach nawigacji, pod kluczem Google, jest licznik zapytań do Google w bieżącym miesiącu (liczone są tylko zapytania, które naprawdę poszły, nie te z pamięci). Od 500 zapytań napis robi się czerwony. Alert budżetu nadal ustawia się w Google Cloud (Rozliczenia → Budżety i alerty).

## Zmiany w 1.5.33 (ekran 5" 2.0.4: odcinki trasy w kolorach wariantów)

Ekran rysuje linię trasy w kolorach odcinków jak panel (szybko niebiesko, kręto pomarańczowo, bardzo kręto czerwono, fioletowa obwódka „Mojego planu”), na stronie Trasa pokazuje kolejne warianty, a na liście tras szkic wybranej trasy w tych kolorach; działa offline, bo warianty są w paczce trasy na karcie. Droga powrotu liczona bez internetu jest teraz turkusowa, żeby nie myliła się z fioletem planu.

## Zmiany w 1.5.32 (warianty odcinków dla ekranu)
- Paczka trasy dla ekranu niesie wariant trasy i wariant każdego odcinka „Mojego planu” (kręto, szybko…),
  żeby ekran 5" mógł rysować odcinki w tych samych kolorach co panel. Starszy program ekranu czyta paczkę jak dawniej.

## Zmiany w 1.5.31 („Mój plan” w kolorach odcinków)
- Trasa „Mój plan” (odcinki o różnych wariantach) jest na mapie rysowana w kolorach odcinków: kręto pomarańczowo,
  szybko niebiesko, bardzo kręto czerwono itd., z fioletową obwódką „Mojego planu”. Kolory zgadzają się z paskiem na karcie.
  Tak samo wygląda zapisana trasa otwarta z „Moich tras”.

## Zmiany w 1.5.30 (mapa w jeździe i wyjeździe)
- Naprawiona mapa w pojedynczej jeździe i w całym wyjeździe: od 1.5.26 zamiast mapy z podkładem pokazywał się
  sam szkic trasy (linia na szarym tle). Teraz jest znowu prawdziwa mapa z kafelkami z kontenera, jak w Trasach.

## Zmiany w 1.5.29 (cały wyjazd jak pojedyncza jazda)
- Widok „Cały wyjazd” ma to samo co pojedyncza jazda: odtwarzanie (przechył, prędkość, przeciążenia, suwak),
  wykresy prędkości, wysokości, przechyłu i spalania (czas | dystans), strefy przechyłu i własny wykres.
- Jazdy wyjazdu idą w nim jedna po drugiej; przerwy między nimi są pominięte, więc odtwarzanie nie stoi na postojach.
- Pojedyncze jazdy dalej otwierasz z listy „Jazdy w tym wyjeździe”, która jest teraz zaraz pod mapą.

## Zmiany w 1.5.28 (krętość tras: bez skrzyżowań, mocniejsze „kręto”)
- °/km zaplanowanej trasy nie liczy już skrętów na skrzyżowaniach (±40 m od skrętu z silnika tras),
  więc trasa przez miasto nie wygląda na krętą tylko dlatego, że skręca na wielu rogach.
- Gdy dwa warianty wychodzą tą samą drogą (różnica poniżej 0,3 km i 1 min), pokazuje się jedna
  karta, np. „Kręto = Bardzo kręto”, zamiast dwóch takich samych.
- Wariant „kręto” mocniej szuka zakrętów (suwak „zakręty” domyślnie 80 zamiast 60). Pomiar na
  6 trasach z domu: kręto jest teraz zawsze między „lekko” a „bardzo kręto”. Własne ustawienia
  suwaków zapisane w panelu zostają bez zmian.
- Narzędzie `narzedzia/kretosc_diag.py` liczy te same trasy w każdym wariancie i porównuje krętość.

## Zmiany w 1.5.27 (serwis w dodatku Pojazdy)

Gdy zainstalowany jest dodatek **Pojazdy** (to samo repozytorium), serwis motocykla prowadzi on: terminy
(data i/lub przebieg), przypomnienia w telefonie i koszty. NT1100 Jazdy w zakładce Stan dalej pokazuje,
ile zostało do każdej pozycji, ale nie wysyła już własnych przypomnień, a jego encje serwisu
(`sensor.nt1100_serwis_*`, przyciski „zrobiony”) znikają – zastępują je encje Pojazdów
(`sensor.pojazdy_nt1100_terminy`). Pozycje serwisu przenoszą się same przy pierwszym uruchomieniu
Pojazdów. Bez dodatku Pojazdy wszystko działa jak dotąd.
## Zmiany w 1.5.26 (wygląd panelu: cel jak w nawigacji, cały wyjazd na mapie)

- **Planowanie trasy** jak w nawigacji: pola **Start** (domyślnie pozycja motocykla albo dom) i **Dokąd jedziesz?**,
  „+ przystanek”, „⇅” zamienia start z celem, ✕ usuwa punkt. Dotknięcie pola (albo „Dokąd jedziesz?” nad mapą)
  otwiera wyszukiwarkę na cały ekran: podpowiedzi w trakcie pisania (bez Entera), na górze pozycja motocykla,
  dom, moja pozycja z telefonu, „Wskaż na mapie”, ulubione i ostatnio wybrane. Wyniki to adresy i miejscowości
  (przez internet) oraz **miejsca z mapy na kartę** (stacje, jedzenie, noclegi…, działają bez internetu).
  Link z Map Google/Apple albo współrzędne też działają. Po wybraniu celu trasa liczy się sama.
- Dotknięcie mapy pokazuje małe menu: **Jedź tutaj**, **Przystanek**, **Start stąd** (nic się nie dodaje przypadkiem).
- **Pinezki**: zielona start, niebieskie przystanki z numerem, czerwona z flagą cel (bez ucinanych napisów).
- Panel Tras w zakładkach **Planuj · Moje trasy · W trasie**; przełącznik **Do celu | Pętla z powrotem**
  (pętla na km albo na czas, także własna długość). „Pomiń miejscowość” → „+ omiń miejscowość” z tą samą wyszukiwarką.
- Warianty tras: duży czas i km, jeden główny przycisk „Wyślij na ekran”. **Moje trasy**: dotknięcie = pokaż,
  obok „Na ekran” i menu ⋯ (symulacja, GPX, usuń).
- **Jazdy → wyjazd** (jazdy połączone przerwą krótszą niż ustawiona): „Cały wyjazd na mapie” z przełącznikiem
  **Kolory: przechył | jazdy** (każda jazda swoim kolorem, numery na początku jazd). W szczegółach jazdy, która
  należy do wyjazdu, przycisk „Cały wyjazd · N jazdy ›”. Lista jazd wyjazdu bez powtórzonej godziny.
- Mapy jazd nie rysują „gwiazdy” z dryfu GPS na postoju (poniżej 5 km/h pozycja stoi, skoki szybsze niż 250 km/h
  są pomijane). Dystans i liczby jazdy się nie zmieniają.
- Motocykl: na górze cztery kafle (przebieg, najbliższy serwis, skrzynka, ekran).
- Do zrobienia po aktualizacji: nic. Ustawienia zostają; „ostatnio wybrane” pamięta przeglądarka telefonu.

## Zmiany w 1.5.25 (ekran 5" 2.0.3: pozycja z własnego GPS, gdy skrzynka nie ma fixu)

Ekran 5" dotąd czekał na pozycję ze skrzynki, nawet gdy ta jeszcze jej nie miała. Teraz, gdy skrzynka jest słyszana, ale od 3 s nie podaje pozycji (zimny start, garaż), ekran jedzie na własnym GPS, a przechył i dane silnika dalej bierze ze skrzynki.

## Zmiany w 1.5.24 (ekran 5" 2.0.2: paliwo, ceny, kalendarz; skrzynka 1.4.5: upadek na sucho)

- **Zatankuj, zanim będzie za późno**: ekran 5" porównuje zasięg z motocykla (skrzynka) ze stacjami
  na trasie z mapy na karcie. Gdy po najbliższej stacji nie ma już żadnej w zasięgu (minus 15 km
  zapasu), albo zasięg spadł poniżej 30 km, nad mapą pojawia się na 20 s żółty pasek
  „Zatankuj: … za 12 km” z dźwiękiem. Każda stacja ogłaszana raz. Bez skrzynki (brak zasięgu) nic się nie dzieje.
- **Stacje z cenami**: na postoju Trasa → „Stacja” przy każdej z 3 stacji cena Pb95 i wiek ceny
  („6,19 zł · 2 h temu”), gdy ekran ma internet (hotspot). Ceny z Google (zgłaszane przez kierowców);
  trzeba wpisać **klucz Google Places** w Ustawieniach nawigacji (Google Cloud, włączone „Places API (New)”;
  darmowy limit miesięczny wystarcza na zwykłe użycie). Bez klucza stacje bez cen, jak dotąd. Dodatek
  pamięta cenę stacji przez godzinę. Dla ekranu: `POST /api/nav/fuel_prices {"places":[{lat,lon,name}]}`.
- **Kalendarz na postoju**: zakładka Dom pokazuje dwa najbliższe wydarzenia z kalendarza HA (np. iCloud
  przez integrację CalDAV): „dziś 14:00 Dentysta”. Encja `calendar.…` w Ustawieniach nawigacji → Planowanie i dom.
- **Nowy cel z telefonu**: gdy trasa przyjdzie z dodatku (skrót iPhone’a „Wyślij na motocykl”, „Wyślij na
  ekran” w panelu), ekran pokazuje na 8 s „Nowy cel: …” (przy nowej wersji tej samej trasy: „Trasa: …”).
- **Skrzynka 1.4.5 – podejrzenie upadku, na sucho**: czujnik ruchu i prędkość: (1) uderzenie ≥ 5 g
  i leżenie ≥ 55° przez 2 s, (2) uderzenie przy ≥ 25 km/h i zatrzymanie w 15 s, (3) leżenie zaraz po jeździe
  bez uderzenia. Skrzynka **nic nie robi** poza wpisem w dzienniku jazdy i w raporcie jazdy („problemy”
  w szczegółach jazdy w panelu: „podejrzenie upadku (na sucho) po 12 min: …”). Po kilku jazdach ocenimy
  fałszywe alarmy, dopiero wtedy ekran zapyta „jesteś cały?” i wyśle wiadomość.
- Zakładka Dom na ekranie: kafle bramy i garażu niższe, pod nimi kalendarz i linia połączenia.
## Zmiany w 1.5.23 (szukanie miejsc po nazwie offline, codzienne sprawdzenie kontenera)

- Kontener dokłada do mapy na kartę **spis nazwanych miejsc** z całej mapy (mapa w wersji 5): stacje,
  restauracje, kawiarnie, noclegi, widoki, przełęcze, serwisy motocyklowe, ładowarki, miejsca odpoczynku,
  z nazwą, marką i miejscowością. Ekran 5" znajdzie je bez internetu po kawałkach słów, bez polskich
  znaków: „orlen bier” = Orlen w Bieruniu, „pod lip” = Karczma Pod Lipą. Najbliższe najpierw.
- Dla sprawdzenia: `/api/nav/miejsca?q=…&lat=…&lon=…` szuka tak, jak ekran.
- Kontener sprawdza codziennie o 4:45 nowe skrypty z repozytorium i, gdy zmienił się format mapy na kartę,
  przebudowuje ją z obecnych danych OSM (bez pobierania i bez zatrzymywania tras). Świeże dane OSM nadal
  raz w miesiącu. Starsze kontenery dopiszą sobie to sprawdzenie przy najbliższej aktualizacji.
- Mapa w panelu dodatku się nie zmienia (wektorowa, ciemna albo jasna, z cieniowaniem gór).

## Zmiany w 1.5.22 (adresy na karcie, cel z ekranu przez hotspot)

- Kontener dokłada do mapy na kartę **spis adresów** (mapa w wersji 4): miejscowości, ulice i numery
  z OpenStreetMap. Ekran 5" wybierze z niego cel bez internetu (wpisujesz bez polskich znaków,
  np. „lakowo”, potem ulicę i numer). Wsie bez ulic (np. „Wola 12”) też są. Dwie miejscowości
  o tej samej nazwie – najpierw bliższa.
- Gdy ekran ma internet (hotspot), pyta dodatek, a dodatek silnik tras w domu: cel wybrany na
  ekranie razem z wariantem i omijaniem, które wybrałeś na ekranie, oraz szukanie w internecie
  (firmy, miejsca) i w ulubionych. Kontener nie jest wystawiony do internetu; drogą jest dodatek
  (adres HA spoza domu wpisany w ustawieniach ekranu).
- Dla sprawdzenia: `/api/nav/adres?miasto=…&ulica=…&nr=…` szuka tak, jak ekran.
- Kontener przebuduje mapę przy najbliższej aktualizacji (od 1.5.23 sprawdza codziennie). Program ekranu z wyszukiwaniem adresów przyjdzie w osobnej
  wersji ekranu.

## Zmiany w 1.5.21 (graf tras do nawigacji offline)

- Kontener dokłada do mapy na kartę **graf tras** (pliki `g_*.ntg` obok kwadratów mapy, mapa
  w wersji 3). Z nim ekran 5" będzie liczył trasę sam, bez internetu: z wyborem wariantu (szybko,
  kręto, bardzo kręto) i omijania (autostrady, płatne, gruntowe, szutrowe) według tych samych
  suwaków co planer. Graf ma też jednokierunkowe i zakazy skrętu. Korków offline nie ma; gdy ekran
  ma internet, może zapytać dodatek o trasę z silnika w domu.
- Kontener sam przebuduje mapę po aktualizacji skryptów (raz, ok. godziny). Mapa na kartę
  urośnie o graf, szacunkowo o kilkaset MB dla całej Polski. Dodatek pobierze go razem z mapą,
  doda do paczki ZIP na kartę i do pobierania przez Wi-Fi (tylko zmienione kwadraty).
- Program ekranu, który z grafu korzysta, przyjdzie w osobnej wersji ekranu. Do tego czasu graf
  leży na karcie i nic nie zmienia.
- Dla sprawdzenia: `/api/nav/offline?from=lat,lon&to=lat,lon&variant=kreto&avoid=autostrady`
  liczy trasę tak, jak policzy ją ekran (długość, czas, punkty).

## Zmiany w 1.5.20 (ekran 5" 2.0.1)

- Ekran 5" 2.0.1: w jeździe małe ikony stacji paliw i restauracji przy trasie (do 150 m od trasy przed
  motocyklem; bez trasy wszystkie w pobliżu). Stacje mają ikonę dystrybutora zamiast litery „P”.

## Zmiany w 1.5.19 (ekran 5" jako główny)

- Ekran 5" jest teraz głównym ekranem na kierownicy. Opis (rozdział „Ekran nawigacji”), instrukcja
  instalacji i lista problemów dotyczą go w pierwszej kolejności. Ekran 2,8" zszedł z motocykla;
  jego opis został niżej jako „Ekran 2,8" (poprzedni)”.
- Tryb **Samochód**: przy policzonej trasie pierwszy jest teraz przycisk „Wyślij na ekran” (ekran 5"
  ma własny GPS, więc prowadzi też w aucie bez skrzynki). „🚗 Jadę (OsmAnd)” zostaje jako zapas.
- Karta „Wersje oprogramowania” porównuje ekran z właściwą paczką (5" z `ekran5`, 2,8" z `ekran`)
  i podaje, gdzie na danym ekranie jest „Sprawdź wersję”.
- Ekran 5" nie był jeszcze sprawdzony na biurku ani w jeździe.

## Zmiany w 1.5.18 (ekran 5")

- Dodatek obsługuje nowy ekran 5" (oprogramowanie 2.x) obok obecnego 2,8". Każdy ekran dostaje
  tylko swoją aktualizację.
- **Brama i garaż**: Ustawienia → Planowanie i dom → pola „Brama” i „Garaż” (encja `cover.…`,
  `button.…`, `switch.…` albo `lock.…`). Ekran 5" pokazuje ich stan na zakładce Dom, a w jeździe
  blisko domu (poniżej 300 m i 15 km/h) dwa duże przyciski. Przycisk działa jak pilot: brama w ruchu
  = stop.
- **Inna trasa na postoju**: ekran 5" dostaje listę 8 ostatnich tras. W domu kopiuje je na kartę,
  więc w trasie można przełączyć się na inną także bez internetu.
- **Do domu**: ekran 5" prosi dodatek o trasę do domu z miejsca, w którym stoi. Bez internetu wraca
  po przejechanej drodze.
- **Oprogramowanie w paczce**: ekran 5" 2.0.0 (mapa lekko pochylona, z drzewkami i numerami dróg,
  teren z mapy 1.5.17) i rejestrator 1.4.4 (wysyła ekranowi 5" pozycję i dane silnika przez
  Bluetooth). Ekran 2,8" zostaje na 1.1.3.

## Zmiany w 1.5.17 (teren w mapie na ekran)

Dotyczy kontenera silnika tras; ekran i dodatek działają jak dotąd.

- Kwadraty mapy na ekran dostają warstwę terenu: lasy (z polanami), łąki i parki, osiedla, przemysł,
  mokradła, cmentarze i boiska. Z niej nowy ekran rysuje mapę w stylu B (pochylona, z drzewkami).
  Obecny ekran tę część pomija. Pola uprawne nie są zapisywane (to tło mapy).
- `aktualizuj.sh` sam pobiera nowe skrypty kontenera z repozytorium (gałąź `main`) i przebudowuje mapę
  na ekran, gdy powstała starszą wersją budowy, także gdy dane OSM się nie zmieniły.
  Wyłączenie: `SAMOAKTUALIZACJA=0` w `/opt/nt1100-trasy/obszar.env`.

## Zmiany w 1.5.16 (ekran 1.1.3)

Dodatek wiezie nowe oprogramowanie ekranu 1.1.3. Ekran zaproponuje je sam (w domu, przy ładowaniu)
albo w Menu → „Sprawdź wersję” → „Aktualizuj 1.1.3”.

- Dolny pasek mówi słowami, co dalej: „w prawo: Wschodnia”, „rondo, 2. zjazd”, „meta: …”, „punkt: …”,
  a przy dalekim manewrze dodaje „· za 12 km”.
- Bez sygnału ze skrzynki pasek pokazuje tylko „brak pozycji” (nie stary manewr ani ograniczenie).
- Menu na postoju: jeden rozmiar napisów, „Restart” i „Usuń trasę” na czerwono. Trasa znika dopiero
  po przytrzymaniu „Usuń trasę” przez 2 s (zwykłe dotknięcie tylko o tym przypomina).
- Ustawienia Wi-Fi ekranu: hasło sieci „NT1100-Ekran” jest nowe przy każdym otwarciu (pokazuje je ekran),
  a zapisane hasła i klucz nie wracają na stronę – puste pole oznacza „zostaw jak jest”.

## Zmiany w 1.5.15 (wygląd)

- Panel nazywa się wszędzie „NT1100 Jazdy”. Plakietka u góry pokazuje, kiedy skrzynka ostatnio się odezwała
  i jej baterię (żółta po 3 dniach ciszy). Trzy kafelki podsumowania w jednym rzędzie.
- Karta jazdy: nazwa albo „skąd → dokąd”, trzy duże liczby (dystans, czas, największy przechył) i jedna szara linia.
  Liczby z przecinkiem. Numer przejazdu tylko w szczegółach.
- Szczegóły jazdy: cztery duże liczby w dwóch rzędach.
- Motocykl: serwis od najbliższego terminu, z paskiem zużycia (żółty od 75%, czerwony po terminie) i małym „✓ Zrobione”.
  Karta „Ekran i mapa” w tym samym układzie co reszta zakładki.
- Trasy: pasek „W trasie” tylko w jeździe albo daleko od domu (wcześniej wisiał zawsze). Gdy mapa się nie wczyta,
  komunikat jest na środku mapy z przyciskiem „Spróbuj jeszcze raz”.
- Motyw domyślnie „jak w telefonie” (ręczny wybór w Ustawieniach → Wygląd zostaje).
- Pole „adres_spoza_domu” w konfiguracji jest domyślnie puste. Jeśli w Ustawieniach panelu adres spoza domu
  jest pusty, wpisz go w Home Assistant: Ustawienia → Dodatki → NT1100 Jazdy → Konfiguracja.

## Zmiany w 1.5.14

- Jazda sprzed zaplanowania trasy nie pokazuje już „Trasa planowana … zgodność 0%”.
- Długie polskie nazwy tras i ulic na ekranie nie kończą się krzaczkiem.
- Objazd korka i „Objazd 1 km” z ekranu nie wpływają na trasę planowaną w tej samej chwili w panelu.
- Szybsze wczytywanie dużych plików GPX i listy jazd; port dla skrzynki odrzuca zapytania bez klucza
  zanim przeczyta ich treść.
- Pełna dokumentacja w repozytorium: katalog `docs/` (architektura, instalacja od zera, problemy, wydanie).

## Wersje oprogramowania

Zakładka **Motocykl** → karta „Wersje oprogramowania” pokazuje w jednym miejscu dodatek, skrzynkę,
ekran i silnik tras: zainstalowaną wersję, najnowszą i co zrobić, gdy jest nowsza (żółta kropka,
u góry strony znaczek „nowa wersja”). Aktualizujesz tylko dodatek: skrzynka pobiera swoją wersję
sama w domowym Wi-Fi, a ekran z zakładki Menu → Sprawdź wersję → Aktualizuj (ekran 2,8":
przytrzymaj ekran → Menu).

## Urządzenie NT1100 (MQTT)

Gdy w Home Assistant działa broker MQTT (dodatek Mosquitto), dodatek sam pobiera jego adres
i login, a encje pojawiają się jako urządzenie „NT1100” (Ustawienia → Urządzenia i usługi → MQTT):
ostatnia jazda (dystans, czas, prędkości, przechyły, paliwo i spalanie szacowane z wtrysku, użycia sprzęgła,
krętość, temperatura, problemy),
kilometry razem i w tym roku, przebieg, serwis (km do terminu + przycisk „zrobione”),
parking (`device_tracker.nt1100_parking`, miejsce końca ostatniej jazdy) i stan skrzynki
(oprogramowanie, ostatni kontakt, bateria, wolne miejsce na karcie).

Bez MQTT najważniejsze czujniki `sensor.nt1100_*` są ustawiane bezpośrednio (jak w 1.1).

## Ustawienia w panelu dodatku

- **Powiadomienie po jeździe**: wybór telefonu z listy. Powiadomienie ma dystans, czas,
  pogodę, krętość trasy, nowe rekordy i problemy jazdy. Osobne przychodzi, gdy do serwisu
  zostaje mniej niż 300 km.
- **Karta pamięci skrzynki**: pojemność i wolne miejsce; opcjonalnie „usuwaj najstarsze jazdy,
  gdy wolnego jest mniej niż X%” (domyślnie nigdy; usuwane są tylko jazdy z pełną kopią w HA).
- **Kopia surowego zapisu przez hotspot**: minimalna zmierzona prędkość (domyślnie 1 Mbit/s,
  „tylko w domu” wyłącza) i bateria skrzynki od 50%.
- **Pogoda na trasie**: Open-Meteo (historia, bez konta) dla startu, co ok. 30 min i końca.
- **Przebieg i serwis**: stan licznika wpisany raz, dalej liczony z jazd; pozycje serwisowe.

## Nawigacja (zakładka „Trasy”)

Planowanie tras dla ekranu nawigacji na kierownicy (ekran 5", także w samochodzie). Trasy liczy silnik tras w kontenerze
Proxmox (katalog `silnik-tras/` w repozytorium, instrukcja w jego README); bez niego działa
wczytywanie plików GPX (np. z Kurvigera).

- **Punkty**: start (pozycja motocykla z ekranu albo dom), dowolna liczba punktów po drodze
  i cel; wyszukiwanie miejsc, wklejenie linku z Map Google/Apple albo współrzędnych,
  kliknięcie na mapie, przeciąganie punktów.
- **Warianty**: najszybciej / kręto / bardzo kręto liczone obok siebie
  (km, czas, krętość, fotoradary, deszcz na trasie); omijanie dróg gruntowych (polnych,
  leśnych), szutrowych (publicznych z nawierzchnią szutrową – osobna opcja), płatnych,
  autostrad i promów; trasa okrężna o zadanej długości.
- **Motocykl / samochód**: przełącznik na górze „Nowa trasa”. W samochodzie liczona jest
  najszybsza trasa (inne warianty można włączyć ręcznie), skrót „jedź do”, objazdy i powroty
  na trasę też liczą się najszybciej, a ekran nie pokazuje wyniku zakrętu. Główna droga w aucie:
  „Wyślij na ekran” i ekran 5" przełożony do samochodu (prowadzi na własnym GPS).
- **Zapas: jazda z OsmAnd (korki)** – gdy ekranu nie ma pod ręką. W trybie samochód przycisk
  „🚗 Jadę (OsmAnd)” zapisuje
  trasę i otwiera arkusz udostępniania (wybierz OsmAnd). Potem dodatek co „Sprawdzanie korków”
  minut patrzy na korki (TomTom) przed telefonem – pozycja z aplikacji Home Assistant
  (`device_tracker` telefonu; domyślnie ten od celu powiadomień, można wpisać w Ustawienia
  nawigacji → Jazda autem). Gdy korek kosztuje co najmniej ustawione minuty, dodatek liczy
  objazd; jeśli jest szybszy, przychodzi powiadomienie – dotknięcie otwiera nowy GPX
  (link z „Adres spoza domu”, podpisany tylko dla tej trasy), dalej „Otwórz w OsmAnd”.
  Jeśli objazd nie jest szybszy, powiadomienie mówi, żeby zostać na trasie. Ten sam korek
  nie wraca co kilka minut. Sprawdzanie kończy się samo 800 m od celu (albo po 8 h,
  albo „Zakończ” na pasku nad punktami). iPhone nie pozwala podmienić trasy w OsmAnd w tle.
  GPX z dodatku (motocykl i samochód) ma też manewry w zapisie OsmAnd (skręty, ronda z numerem
  zjazdu) i czas przy każdym punkcie, więc OsmAnd prowadzi głosowo po trasie z dodatku bez
  „Dołącz do dróg” i pokazuje dobry czas przyjazdu.
- **Ulubione miejsca** (szkoła, praca...): gwiazdka ☆ przy wyniku wyszukiwania albo przy punkcie
  trasy zapisuje miejsce. Nad punktami trasy są przyciski ulubionych (i domu) – dotknięcie dodaje je
  do trasy; na mapie żółte kropki. Zmiana nazwy, kolejność i usuwanie: Ustawienia nawigacji →
  Planowanie i dom. Skrót iPhone’a „jedź do” rozumie samą nazwę, np. `text=Praca`.
- **Pomiń miejscowość**: przy wyniku wyszukiwania przycisk „Pomiń” (albo wpisz „pomiń Wadowice”),
  albo „+ pomiń miejscowość” i dotknij mapy. Trasa omija koło wokół miejscowości (czerwone
  przerywane na mapie); dotknięcie ✕ usuwa. Objazdy z ekranu też je omijają.
- **Trasa okrężna jednym dotknięciem**: 50 / 100 / 150 / 200 km albo 30 min / 1 h / 1,5 h / 2 h / 3 h
  od startu (bez startu: od domu). Na czas: dodatek dobiera długość tak, żeby czas jazdy
  wyszedł bliski wybranemu (każdy wariant krętości osobno).
- **Krętość po swojemu**: w ustawieniach nawigacji suwaki każdego wariantu (unikaj głównych,
  szukaj zakrętów, dłuższa trasa) i progi opisu krętości w °/km (prosta / lekko kręta /
  kręta / bardzo kręta; dotyczą tras i jazd).
- **Mój plan**: przy 3 i więcej punktach między każdymi dwoma punktami jest przycisk krętości
  odcinka; stuknięcie otwiera wybór (najszybciej / kręto / bardzo kręto / jak cała
  trasa), a odcinki na mapie mają kolor wybranego wariantu (np. dojazd szybko, potem bardzo kręto). Dodatek liczy każdy odcinek osobno i skleja je w dodatkową
  trasę „Mój plan” (pierwsza karta, z paskiem udziału wariantów); objazd z ekranu zachowuje wariant pozostałych odcinków.
- **Mapa po policzeniu jest zablokowana** dla punktów: przesuwasz i powiększasz ją normalnie,
  ale kliknięcie nie dodaje punktów, a punktów nie da się przeciągnąć. 🔒 w rogu odblokowuje
  edycję, ⤢ wraca do widoku całej trasy, ⛶ chowa panel (sama mapa). Gest „wstecz” w aplikacji HA
  nie wyrzuca z zakładki Trasy.
- **Wyślij na ekran**: trasa trafia na ekran przy najbliższym połączeniu (dom albo hotspot).
  Zapisane trasy można pokazać, ustawić na ekran, pobrać jako GPX albo usunąć.
- **GPX dla kolegi**: przycisk „GPX” przy policzonym wariancie (zapisuje trasę bez wysyłania
  na ekran) albo przy zapisanej trasie. Na telefonie otwiera się arkusz udostępniania
  (Wiadomości, WhatsApp, Pliki), na komputerze plik się pobiera.
- **Skrót iPhone’a „Wyślij na motocykl”**: udostępnij miejsce z Map do skrótu, który
  otwiera adres `ADRES-SPOZA-DOMU/api/nav/goto?klucz=KLUCZ&text=LINK` (klucz i adres
  w zakładce Ustawienia). Trasa liczy się z pozycji motocykla domyślnym wariantem.
- **Po drodze**: po wybraniu policzonego wariantu albo „Pokaż” przy zapisanej trasie pod
  planerem pojawia się lista miejsc do 2 km od trasy (stacje, jedzenie, kawa, nocleg, widoki,
  serwis moto, ładowarki) z nazwą, kilometrem trasy i odległością od trasy; „Dodaj” wstawia
  miejsce jako punkt po drodze we właściwej kolejności.
- **W trasie** (karta na górze zakładki, wygodna na telefonie): pozycja motocykla z ekranu
  (gdy łączy się przez hotspot) albo z telefonu i najbliższe miejsca przed Tobą na bieżącej
  trasie (bez trasy: wokół). „Jedź tam” wysyła miejsce na ekran jako postój: ekran prowadzi
  do niego i wraca na trasę ok. 300 m dalej, reszta planu zostaje bez zmian.
- **POI na mapie**: kolorowe punkty z legendą; przy dużym obszarze pokazana jest równomierna
  część punktów (przybliż, żeby zobaczyć wszystkie).
- **Mapa na kartę ekranu**: dodatek pobiera ją z kontenera (raz dziennie sprawdza nowszą), za
  każdym razem tylko kwadraty, które się zmieniły (suma kontrolna w manifeście). Pierwsze wgranie
  najszybciej z paczki ZIP: zakładka Motocykl → „Ekran i mapa” → paczka ZIP na kartę, rozpakuj ją na
  kartę ekranu (od 1.5.42 folder `m6` z podfolderami; ekran 5" od 2.5.0). Dalej ekran dociąga w domu po Wi-Fi tylko zmienione kwadraty,
  najpierw okolicę domu i bieżącej trasy. Mapa ekranu ma też wodę, rzeki i nazwy miejscowości.
- **Przebudowa w kontenerze**: w tej samej karcie widać etap (np. „mapa do przeglądarki 3/5”)
  i czas od startu; w tym czasie trasy mogą się nie liczyć.
- **Korki**: opcjonalny klucz TomTom (darmowy limit dzienny wystarcza); ekran sprawdza
  zdarzenia na trasie co kilka minut przez hotspot.
- **Zgodność jazdy z planem**: w szczegółach jazdy pojawia się trasa planowana, procent
  zgodności, odstępstwa i zdarzenia z ekranu (objazdy, pominięte punkty).
- **Ustawienia nawigacji**: adresy silnika i mapy, klucz TomTom, domyślny wariant,
  próg pochyłu dla wyniku zakrętu, częstość korków, próg zjazdu z trasy, dom.

### Ekran nawigacji (5")

Główny ekran na kierownicy to ekran 5" (oprogramowanie 2.x). Ma własny GPS, więc prowadzi także
bez skrzynki (np. przełożony do samochodu). Na motocyklu skrzynka (od 1.4.4) dosyła mu przez
Bluetooth swoją pozycję i dane z motocykla (obroty, bieg, gaz, temperatura, kody błędów); skrzynka
zaczyna nadawać ok. 20 s po włączeniu zapłonu. Trasę, mapę, ustawienia i nowe oprogramowanie
ekran dostaje z dodatku (port 8098, ten sam klucz co skrzynka), w domu przez Wi-Fi, w trasie przez
hotspot telefonu.

**Pierwsze uruchomienie.** Program wgrywa się raz kablem USB-C (obraz pełny `ekran5-…-full.bin`
leży razem ze źródłami, nie ma go w tym repozytorium). Ekran bez ustawień otwiera sieć Wi-Fi
„NT1100-Ekran” (hasło pokazuje sam ekran, przy każdym wejściu w ustawienia nowe). Na stronie
`http://192.168.4.1` wpisz Wi-Fi domowe, hotspot telefonu, adres dodatku w domu (`http://IP-HA:8098`),
adres spoza domu i klucz; tam też jasność, wygląd (ciemny / jasny w dzień / jasny), telefon
i dźwięki. Od ekranu 2.3.1 te same pola (Wi-Fi, hotspot, adresy, klucz) można sprawdzić i poprawić na samym
ekranie: Menu → Ustawienia (hasła ukryte do „Pokaż hasła”, „Zapisz” uruchamia ekran ponownie). Mapa: paczka ZIP na kartę (zakładka Motocykl → „Ekran i mapa”). Później dodatek sam
oferuje nowsze oprogramowanie (`ekran5.bin`), a w domu wgrywa na kartę ulubione i ostatnie trasy.

**Zakładki na postoju**: Trasa, Pogoda, Dom, Motocykl, Muzyka, Telefon, Menu.
- **Trasa**: Objazd 1 km (korek, roboty), Objazd 5 km (zamknięta droga), Pomiń punkt, Inna trasa
  (z karty, bez internetu), Stacja, Jedzenie, Do domu, Koniec (usunięcie trasy: przytrzymaj 2 s).
- **Pogoda**: prognoza na trasie z planowania (deszcz, wiatr, temperatura).
- **Dom**: brama i garaż (encje z Ustawień → Planowanie i dom), drugi dotyk = Stop. Blisko domu
  (poniżej 300 m i 15 km/h) te przyciski pojawiają się same.
- **Motocykl**: dane ze skrzynki i kody błędów; **Muzyka** i **Telefon**: z iPhone’a.
- **Menu**: jasność, Pobierz mapę, Sprawdź wersję / Aktualizuj, dźwięk, Ustawienia Wi-Fi, Demo trasy,
  Restart.

**W jeździe** przytrzymanie ekranu 1,5 s otwiera stronę Trasa z dużymi przyciskami.
Mapa jest lekko pochylona, z drzewkami, numerami dróg i terenem z mapy na karcie; gdy ekran nie
nadąża z rysowaniem, sam przechodzi na płaską. W jeździe kurs jest u góry, na postoju północ.

**Telefon**: iPhone → Ustawienia → Bluetooth → „NT1100 Ekran 5” → zezwól na powiadomienia.
Odpowiedź na wiadomość głosem przez Siri w kasku.

**Zasilanie**: ekran gaśnie, gdy skrzynka milczy 3 min (30 min przy ładowaniu) albo po 10 min postoju,
i budzi się dotykiem, gdy skrzynka znów nadaje albo gdy ruszysz. Zgaszony na samej baterii wyłącza się
całkiem po 20 min, a na zasilaniu 12 V po 6 h.

### Ekran 2,8" (poprzedni)

Zszedł z motocykla. Od wersji 1.5.35 dodatek nie ma już jego oprogramowania (paczki `ekran`) i niczego mu nie proponuje; ekran zostaje na 1.1.3. Opis poniżej dotyczy tylko jego.

Ekran 2,8" dostaje pozycję ze skrzynki (od oprogramowania skrzynki 1.4.1), a trasę,
mapę i ustawienia z dodatku (port 8098, ten sam klucz co skrzynka). Pierwsze uruchomienie:
ekran otwiera własną sieć Wi-Fi „NT1100-Ekran” (hasło pokazuje sam ekran; od ekranu 1.1.3 przy każdym
uruchomieniu ustawień jest nowe, 8 cyfr, wcześniej stałe `nt1100ekran`); na stronie
`http://192.168.4.1` wpisz Wi-Fi domowe, hotspot telefonu, adres dodatku w domu
(`http://IP-HA:8098`), adres spoza domu i klucz. Dodatek pokazuje ekran w zakładce
Motocykl (ostatnia pozycja, bateria, wersja) i sam oferuje mu nowsze oprogramowanie
(`ekran.bin`, w domu, przy ładowaniu). Na postoju ekran ma strony Stan / Pogoda / Jazda / Menu
(jasność, pobranie mapy, aktualizacja, Wi-Fi, restart, usunięcie trasy – od 1.1.3 dopiero po przytrzymaniu 2 s); przytrzymanie ekranu
1,5 s otwiera menu „Objazd 5 km / Pomiń punkt / Objazd 1 km / Tankowanie / Jedzenie”.

**Tankowanie / Jedzenie** (ekran od 1.0.1): ekran sam, z mapy na karcie, znajduje 3 najbliższe
stacje albo miejsca z jedzeniem przed Tobą na trasie (do 40 km, do 1,5 km od trasy; bez trasy:
w promieniu 6 km, najpierw w kierunku jazdy) i pokazuje nazwę, odległość i ile od trasy.
Dotknięcie wybiera miejsce: ekran od razu prowadzi tam z mapy (zielony znacznik i linia),
a gdy jest połączenie, dodatek liczy trasę przez to miejsce i z powrotem na plan. Postój
kończy się po dojechaniu (60 m), nową trasą albo przyciskiem „Koniec postoju” w menu.

**Strona skrzynki a ekran** (skrzynka od 1.4.3): skrzynka nadaje do ekranu także w trybie strony skrzynki. Ekran widzi ją wtedy jako postój, bez pozycji.

Ekran od 1.0.7 jest domyślnie ciemny (jak makieta); w ustawieniach ekranu „Wygląd” można wybrać: ciemny zawsze, jasny w dzień (ciemny w nocy) albo jasny zawsze. Od 1.0.8 wygląd odpowiada makiecie: górny pasek w kolorze stanu (zielony, żółty „brak GPS”, czerwony „brak skrzynki”), widok dzielony (strzałka + mapa) przed skrętem, zoom zależny od odległości do skrętu, przechylony motocykl w wyniku zakrętu.

**Telefon (ekran 1.0.9).** Ekran łączy się z iPhone’em przez Bluetooth, bez żadnej aplikacji: pokazuje wiadomości i połączenia (na postoju można odebrać albo odrzucić), steruje muzyką (poprzedni, pauza, następny), bierze z telefonu godzinę i pokazuje jego baterię. Parowanie jeden raz: iPhone → Ustawienia → Bluetooth → „NT1100 Ekran” → zezwól na powiadomienia. W Ustawieniach → Powiadomienia ustaw „Pokazuj podglądy” na „Zawsze” albo „Gdy odblokowany”, inaczej zamiast treści przyjdzie samo „Powiadomienie”. Potem telefon łączy się sam. Na postoju jest piąta zakładka „Telefon”; w jeździe wiadomość pojawia się na chwilę w prawym górnym rogu mapy, nie zasłaniając strzałki. W ustawieniach ekranu są pola „Telefon” (włącz/wyłącz) i „Dźwięki”.

**Szybsze Wi-Fi (ekran 1.0.10).** Ekran pamięta ostatnią sieć, do której się połączył, i łączy się z nią od razu, bez skanowania. Gdy jej nie ma, robi jedno krótkie skanowanie i wybiera najsilniejszą znaną sieć w zasięgu, zamiast czekać na każdą po kolei. Hotspot iPhone’a (czasem niewidoczny w skanie) próbuje „na ślepo” tylko w jeździe. Od 1.1.1 ekran po włączeniu najpierw przez 20 s szuka skrzynki, a dopiero potem łączy się z Wi-Fi; gdy na sieci nie słyszy skrzynki, po skończonych zadaniach rozłącza się (także w domu) i wraca do szukania, więc nie trzeba wyłączać i włączać skrzynki.

**Bateria ekranu (ekran 1.0.11).** W zakładce Stan jest wiersz „bateria ekranu”: procent, napięcie i „ładuje się”, a bez podłączonego akumulatora „brak akumulatora”.

**Menu ekranu (ekran 1.1.2, układ od 1.1.3).** „Sprawdź wersję” pokazuje na przycisku „Sprawdzam...”, potem „Masz najnowszą”, „Brak Wi-Fi” albo „Brak odpowiedzi”; gdy jest nowsza wersja, przycisk zmienia się na podświetlone „Aktualizuj X”. „Ustawienia Wi-Fi” uruchamiają ekran ponownie prosto w stronę ustawień.

**Mapa z tłem (ekran 1.1.0).** Ekran rysuje pod drogami wody (jeziora, zbiorniki, z wyspami), rzeki i kanały, a na mapie nazwy miejscowości (przy oddaleniu tylko większe). Aktualizując mapę, pobiera tylko kwadraty, które się zmieniły (porównuje rozmiar i sumę kontrolną), w wersji skompresowanej, a kwadraty spoza mapy usuwa. Mapa skopiowana na kartę z ZIP-a jest przyjmowana bez ponownego pobierania.

**Demo trasy** (ekran od 1.0.2): ekran jedzie trasę sam, bez skrzynki i bez wychodzenia
z domu. Bez skrzynki dotknij „Demo trasy” pod napisem „Szukam skrzynki...” (albo na postoju:
strona Menu → „Demo trasy”). Jedzie trasę, która jest na ekranie, a gdy jej nie ma, wbudowaną
trasę próbną (22 km). „Motocykl” trzyma limity, zwalnia przed zakrętami (pochył
do ok. 23°), raz zjeżdża ok. 230 m w bok („wróć na trasę”) i stoi 50 s na pierwszym punkcie po
drodze (pojawiają się strony postoju). Na mapie widać plakietkę DEMO; dotknięcie w trakcie
jazdy przełącza tempo ×1 / ×4. Przytrzymanie 1,5 s: menu z „Szybciej ×4”, „Koniec demo”,
Tankowanie / Jedzenie. Demo niczego nie wysyła do dodatku i kończy się samo minutę po
dojechaniu do celu. Mapa na karcie jest potrzebna tylko do tła mapy, nazw dróg i Tankowania.

**Usypianie i bateria** (ekran od 1.0.3): ekran gaśnie 3 min po tym, jak skrzynka przestanie nadawać (30 min przy ładowaniu), albo po 10 min postoju bez ruchu. Wcześniej przez 10 s pokazuje „Wyłączam się”, a dotknięcie to odwołuje. Nie gaśnie w trakcie pobierania ani w trybie demo. Budzi się dotykiem, po podłączeniu ładowania i sam po włączeniu motocykla (co 30 s nasłuchuje skrzynki, po 6 h co 2 min). Ikonka baterii ma błyskawicę przy ładowaniu (ładowanie jest rozpoznawane z napięcia). Poniżej 15% ekran pokazuje „Słaba bateria”, a poniżej 3,4 V wyłącza się.

**Symulacja w przeglądarce** (dodatek od 1.4.5): w zakładce Trasy → Zapisane trasy
przycisk „Dodaj trasę demo” zapisuje tę samą trasę próbną (z fotoradarem,
odcinkowym pomiarem i postojem; „Na ekran” wysyła ją na ekran). Przycisk „Symulacja” przy
każdej trasie odtwarza przejazd na mapie i obok pokazuje uproszczony podgląd ekranu
(skręty, fotoradary, limit, wynik zakrętu), w tempie ×1 / ×4 / ×10.

## Konfiguracja dodatku

- **powiadomienie**: (starsze) usługa powiadomień bez `notify.`; wybór w panelu ma pierwszeństwo.
- **adres_spoza_domu**: adres dodatku przez Cloudflare (np. `https://nt1100.twojadomena.pl`); pokazywany w Ustawieniach
  i używany w linkach do tras GPX poza domem. Domyślnie pusty.
- **klucz**: zostaw puste; dodatek wygeneruje klucz sam.
- **mqtt_host / mqtt_port / mqtt_user / mqtt_password**: zostaw puste, by użyć brokera z Home Assistant.
  Własny użytkownik: wpisz tylko `mqtt_user` i `mqtt_password`.

## Klucze kolegów (1.7.11)

Koledzy Apex dostają **osobny klucz do tras online** (wydawany ze Stacji razem z kodem zaproszenia, odwoływany ze Stacji), a nie wspólny klucz ekranu. Klucz kolegi **tylko liczy trasy**:
- dozwolone: `GET /api/nav/ping`, `POST /api/nav/search` (bez ulubionych Adriana), `POST goto` i `POST loop` (trasa w odpowiedzi z `pts`, `cum`, `times`, `zapisano: false`; start wyłącznie z żądania, nigdy z pozycji ani domu Adriana), `POST /api/nav/wx` (pogoda dla podanych punktów);
- nic nie trafia do wspólnego stanu (lista tras, trasa bieżąca, ostatnie miejsca, pozycja ekranu, ustawienia, ulubione, dziennik); wszystko inne daje 403;
- limit 40 zapytań na minutę na klucz (chroni klucze TomTom/HERE i silnik tras), przekroczenie daje 429;
- w pliku `klucze-kolegow.json` leżą tylko skróty SHA-256 kluczy.

Zarządzanie (tylko klucz ekranu z sieci domowej, czyli Stacja): `POST /api/nav/kolega-dodaj {id, hash, imie}`, `POST /api/nav/kolega-odwolaj {id}` (działa od razu), `GET /api/nav/kolegi` (lista bez skrótów, ze statystyką).


## Pole `zapisana` przy trasie (1.7.12)

Każda trasa w odpowiedziach (`route`, `routes`, lista tras, `ping`) ma pole `zapisana`: **true tylko dla trasy zapisanej z planera** (`POST /api/nav/send`),
**false** dla wyniku liczenia przez tablet albo ekran (`goto`, `loop`), podglądu wariantu i testu oraz dla klucza kolegi. `ping` dodaje je do obiektu
`route` obok `id`, `version`, `name`, `km`. Aplikacja czyta `route.zapisana`; brak pola (trasy sprzed 1.7.12) traktuje jako fałsz. Trasa zapisana z planera
zostaje zapisana po objeździe. Import GPX (`POST /api/nav/gpx`) też daje `zapisana: true` (od 1.7.13, decyzja Adriana).

Klucz kolegi w logu dodatku (1.7.12): tylko liczba zapytań (jedna linia co 50 zapytań: imię i licznik) oraz typ błędu. Bez ścieżki, współrzędnych, celów,
tekstu szukania i trasy. Dodatek nie ma dziennika dostępu HTTP. Trasy, ostatnie cele, ulubione i dziennik jazd klucz kolegi nie dotyka.

Od 1.7.14 klucz kolegi nie obsługuje `GET /api/nav/search` ani `GET /api/nav/goto` (dane w adresie trafiają do logów pośredników, np. Cloudflare): szukanie to
`POST /api/nav/search {"q","lat","lon"}`, trasa to `POST /api/nav/goto` z treścią JSON. Silnik tras (`silnik-tras/config.yml`) nie loguje już zapytań o trasę ze
współrzędnymi (RouteResource: WARN; wchodzi po restarcie usługi `nt1100-trasy`), a instalatory ustawiają dziennik systemowy na 7 dni / 100 MB.

## Skręty z silnika tras po regułach kąta z ekranu (1.7.18)

Wskazówki z silnika tras (GraphHopper) przechodzą przez `refine_turns` w `nav.py`: reguły z `groute.cpp` (firmware, commit 3c38049; Adrian i Paweł 30.11,
fałszywe i powtórzone skręty): kąt przy samym węźle (25 m), szerokie okno 15–60 m tylko wygasza małe skoki kształtu, lekki skręt poniżej 20° znika, ta sama ulica
łagodnie zakręcająca (poniżej 45°) nie jest skrętem, a rodzaj skrętu wynika z kąta przy węźle (progi 45/120/165°; przeciwny kierunek niż w silniku: zostaje
wskazówka silnika). Ronda, „trzymaj się” (rozwidlenia), zawracanie, punkty, prom i meta bez zmian. Bez topologii grafu nie znamy dróg odchodzących w bok, więc reguły
oparte na sąsiednich drogach (np. `others == 0`, `closeOthers`) nie są przeniesione; to przybliżenie z kształtu trasy i nazw ulic, nie ten sam kod.
## Auto: własne omijanie, limit zapytań do silnika (1.7.16)

- **Tryb auto ma własne domyślne omijanie** (`avoid_auto`, domyślnie tylko `gruntowe`): „najszybciej” w samochodzie nie omija już płatnych dróg i autostrad. Motocykl zostaje przy `avoid` (domyślnie gruntowe + płatne). Ustawienie: `POST /api/nav/settings {"avoid_auto": [...]}`.
  Własne omijanie wysłane w zapytaniu (`avoid`) i omijanie zapisane w trasie mają pierwszeństwo, jak dotąd.
- **Limit równoległych zapytań do silnika tras: 3** (`NT1100_GH_ROWNOLEGLE`). Pomiar 30.11: zwykła trasa ok. 0,29 s CPU, przepustowość rośnie do 3 równoległych i nasyca się przy 4 vCPU (ok. 14 zapytań/s); `plan` × `gh_mix` mógł wysłać do 16 naraz.
- **Nie zmieniono:** `heading` przy reroute. Test na żywym silniku (30.11) pokazał, że `heading` jest przyjmowany, ale nie zmienia trasy (zarówno z LM, jak i z `lm.disable`, także z `heading_penalty` 3000), więc samo jego wysyłanie niczego by nie naprawiło.
- **Omijanie płatnych (`platne`) nie obejmuje już `toll == HGV`** (e-TOLL tylko dla ciężarówek): dla motocykla i auta te odcinki są darmowe. Wcześniej reguła omijała też państwowe odcinki A2/A4, co na zmierzonych trasach dawało od +66% do +84% czasu (Wrocław–Katowice 107 → 177 min, Warszawa–Łódź 79 → 146 min). Płatne dla wszystkich (`toll == ALL`, np. część A4 Katowice–Kraków, A1) nadal są omijane.

## Poprawki trasy z audytu silnika (1.7.17)

Zmierzone 30.11 na żywym silniku (38 tras × 4 warianty, ok. 500 zapytań). Każda poprawka to osobny PR; ta wersja zbiera je pod jednym numerem.
- **Motocykl domyślnie nie omija płatnych** (decyzja Adriana 30.11): domyślne omijanie to tylko `gruntowe`. Zapisane ustawienie `avoid` ma pierwszeństwo: jeśli w ustawieniach dodatku jest `platne`, trzeba je odznaczyć. Dla auta osobno `avoid_auto` (1.7.16).
- **Drogi leśne i polne (`track`) całkowicie zablokowane** w omijaniu gruntowych (wcześniej ×0,05; pomiar: mnożniki 0,05, 0,005 i 0,0005 dawały identyczną trasę, do 15% pętli po tracku, tylko 0 je usuwa, bez wydłużania tras). Punkt startu lub celu leżący na tracku przyciąga się do najbliższej dozwolonej drogi (do ok. 1 km). Siła ustawiona poziomem 1–5 działa jak dotąd. **Bruk i kostka karane** (`COBBLESTONE` ×0,4, `PAVING_STONES` ×0,75).
- **„Bardzo kręto” wyraźnie kręciej niż „kręto”:** mocniejsza kara za proste odcinki i drogi główne; pomiar na 13 trasach: mediana +13–15% czasu względem „kręto” (wcześniej +1,2%).
- **Pętle o zadanej długości:** do 4 prób z innym seedem i kierunkiem (+90°) przy błędzie 400 silnika („Could not find a valid point”, pętle 200 km z Wisły i Kłodzka) i korekta zamówienia, gdy długość odbiega o więcej niż 20% (pomiar: 50 km → 48–106 km); przy samych błędach jedna próba z pętlą 75% długości.
- **Prędkości w zabudowie:** gdy graf silnika ma `urban_density` (po pełnym imporcie z nowym `config.yml`), model motocykla ogranicza prędkość: miasto 40, zabudowa 55 km/h. Dodatek sprawdza w `/info`, czy graf ma ten encoded value, więc do czasu importu nic się nie zmienia. Dla auta bez tych limitów.
- **Czujnik i alarm silnika tras:** `binary_sensor.nt1100_silnik_tras` (on/off, atrybut `przebudowa`), sprawdzany co minutę; po 3 minutach niedostępności (poza przebudową w kontenerze) powiadomienie, drugie po powrocie. W kontenerze `zdrowie.sh` (cron) restartuje zawieszony silnik.
- **Nie zrobione:** `motorcycle=no` (GraphHopper 10.0 nie ma `motorcycle_access`: test importu na kopii dał „Unknown encoded value”; wymaga GraphHopper 11), ETA wg krętości (EV `curvature` na krętych odcinkach to 0,88–1,0, bo graf dzieli je na krótkie krawędzie; potrzebne dane z rzeczywistych przejazdów).
- **Spójność z urządzeniem:** router na urządzeniu (`groute.cpp`, `siec.py`, `graf.py`) liczy po staremu („bardzo kręto”, tracki, bruk): gdy ekran albo telefon liczy sam, wynik może różnić się od dodatku. Wyrównanie wymaga zmiany w firmware i przebudowy mapy.


## R8.2: sesje jazdy legacy i retencja
- `legacy_ride_session_enabled: true` w `/data/apex-route-v2.json` (niezależnie od `enabled`, domyślnie false) ogłasza capability `legacy_ride_session_v1` autoryzowanemu pingowi legacy; trio `ride_session_id`+`ride_seq`+`request_id` jest wszystko albo nic.
- Aktywne referencje (bieżąca trasa, jazda do 10 min, oczekująca przesyłka) blokują archiwizację i dają „W użyciu”. Trwałe referencje (historia, stare jazdy, sesje legacy, obiekty v2) nigdy nie pozwalają na kasowanie, ale nie blokują odwracalnego archiwum.
- Fizyczne kasowanie jest wyłączone. Podglądy ponad limit są odłączane (`library_inventory`), pliki zostają. Plan retencji: `route_inventory.py --plan` (tylko odczyt, `deletion_authorized:false`).
