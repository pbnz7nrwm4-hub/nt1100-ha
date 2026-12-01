# Harmonogram i publikacja w Stacji: propozycja API agenta map (do uzgodnienia z Makiem)

Zasada: jedno źródło prawdy to agent map na Macu (apex-mapy). Stacja niczego nie planuje sama, tylko pokazuje i wysyła polecenia. Dziś Stacja czyta `/status.json`, `/katalog` i wysyła formularze `POST /akcja` (`op=buduje_wymus|wstrzymaj|wznow|publikuj`, `potwierdzam=tak`).

## Nowe odczyty (JSON, tylko LAN)
`GET /harmonogram.json`
```
{ "strefa": "Europe/Warsaw",
  "zadania": [
    { "id": "budowa-polska", "nazwa": "Budowa mapy Polska", "opis": "w nocy 01:00–06:00, gdy jest nowsza mapa OSM",
      "wlaczone": true, "publikuje": false,
      "termin": {"typ": "okno_nocne", "od": "01:00", "do": "06:00"},        // albo {"typ":"miesiac","dzien":1,"godzina":"02:00"}
      "nastepne": "2026-12-02T01:00:00+01:00", "ostatnie": {"start": "...", "koniec": "...", "wynik": "ok|blad", "raport_id": "..."},
      "dziala_teraz": false } ] }
```
`GET /raport.json?id=<raport_id>` (po budowie): `{ "id", "zadanie", "rozmiar_mb", "delta": {"rozmiar_mb": 18, "drogi_km": 212, "poi": 1904, "ciekawe_plus": 112, "ciekawe_minus": 37}, "ostrzezenia": ["..."], "wzgledem": "polska 2026-11-30" }`

## Nowe polecenia (`POST /akcja`, formularz jak dziś)
- `op=zadanie_wlacz` / `zadanie_wylacz` + `id=`
- `op=zadanie_termin` + `id=` + pola terminu (`okno_od`, `okno_do` albo `dzien`, `godzina`); agent waliduje i odpowiada błędem po polsku
- `op=zadanie_uruchom` + `id=` + `potwierdzam=tak` (poza oknem nocnym wymagane)
- `op=publikuj` + `region=` + `potwierdzam=tak` (jak dziś; PIN sprawdza Stacja, agent nadal wymaga potwierdzenia)

## Zasady
- Publikacja tylko ręczna (przycisk w Stacji za PIN-em), zadania cykliczne nigdy nie publikują.
- Odpowiedzi agenta: krótki tekst po polsku (Stacja go pokazuje); kody HTTP jak dziś (403 brak zgody, 409 zajęty).
- Stare wersje Stacji ignorują nowe pola; Stacja ukrywa widok, jeśli `/harmonogram.json` odpowie 404 (agent bez harmonogramu).
- Ciekawe miejsca co miesiąc: zadanie `ciekawe-miesiecznie`, wynik w raporcie (plus/minus), bez publikacji.

## Pytania do Maca
1. Czy agent ma już stały identyfikator zadania i zapis „następne uruchomienie”? Jeśli nie, `id` z tabeli wyżej.
2. Gdzie agent trzyma raport po budowie (są już liczby kafli/poi/ostrzeżeń)? Wystarczy mi plik JSON z deltą względem opublikowanej wersji.
3. Czy `zadanie_uruchom` ma omijać okno nocne (jak dziś „buduj wymuś”)?

## Parametry (dodane 1.12 po uwadze Adriana: wszystko, co da się ustawić, ma być w GUI z opisem)
`GET /parametry.json`:
```
{ "grupy": [ { "id": "ciekawe", "nazwa": "Ciekawe miejsca (comiesięczna kuracja)",
    "parametry": [ { "id": "ciekawe_cel", "nazwa": "Cel liczby miejsc", "opis": "...po ludzku...", "typ": "liczba|tekst|lista|przelacznik",
       "wartosc": 3500, "domyslna": 3500, "min": 500, "max": 10000, "jednostka": "miejsc",
       "kiedy": "od_razu|po_budowie|po_imporcie", "wlasciciel": "agent|dodatek" } ] } ],
  "historia": [ { "kiedy": "...", "id": "poi_limit", "bylo": 60000, "jest": 100000 } ] }
```
`POST /akcja`: `op=parametr_ustaw&id=<id>&wartosc=<...>` (agent waliduje zakres/typ i odpowiada po polsku, zapisuje do historii i do profilu budowy, NIE publikuje), `op=parametr_domyslny&id=<id>` (jeden) albo bez `id` (wszystkie z potwierdzeniem), `op=parametr_cofnij&wpis=<n>`.
Parametry z `wlasciciel: dodatek` (kara „szybko”, domyślne omijanie) Stacja ustawia sama przez API dodatku (`POST /api/nav/settings`, dodam klucz `di_szybko`); reszta idzie przez agenta. Stacja za każdą zmianę wymaga PIN-u i prowadzi własny dziennik zmian (kto/kiedy/było/jest) dla parametrów dodatku; dla parametrów agenta historię zwraca agent.
Lista parametrów z poprzedniej wiadomości Adriana: kara „szybko” (di), domyślne omijanie, limity poi.json (punkty, MB), grupy punktów, próg/cel/promień/limit na komórkę kuracji, alarm >20%, termin i okno nocne, źródło skryptów (main/gałąź; publikacja z gałęzi zablokowana).
