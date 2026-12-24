# Stacja 1.7 – dokumentacja techniczna (utwardzenie operacyjne)

Stan na 24.12.2026. Opisuje to, co jest w kodzie (`stacja/stacja.py`, `stacja/apex.py`, `stacja/www/apex.html`, `stacja/instaluj.sh`).
Funkcje sprzed 1.7 opisuje `README.md`; tu jest to, co 1.7 zmienia, i kontrakty, na których polega.

## 1. Architektura i granice

| Składnik | Gdzie | Rola | Czego NIE robi |
|---|---|---|---|
| Stacja | LXC 140, port 8990, tylko sieć domowa | panel operatora (PIN), API tabletu (klucz aplikacji), pośrednik do agenta map | nie buduje map, nie liczy tras, nie obsługuje sprzętu Tab5 (USB, esptool, wgrywanie) |
| Serwer map dla kolegów | ten sam proces, 127.0.0.1:8992 (wystawiany przez Funnel) | tylko `/m/join`, `/m/manifest.json`, `/m/map.zip` (klucz kolegi) | nie podaje panelu ani API tabletu (wszystko inne = 404) |
| Agent map | Mac Studio (`lokalne-ai`, `panel_pl.py`) | budowa, podpis, publikacja map | Stacja tylko czyta `status.json` i zleca operacje formularzem |
| Dodatek tras (HA) | Home Assistant | trasy online dla kolegów, liczniki | opcjonalny |
| Serwis Ekipy | LXC 140, 8765 | uwagi od kolegów | opcjonalny |
| Aktualizator | systemd w LXC 140 (`stacja-aktualizuj`, co godzinę) | pobiera kod z Forgejo, restartuje usługę, gdy `/api/stan` ma `"zadanie": null` | |

Bez zależności spoza biblioteki standardowej Pythona. Dane: `/var/lib/stacja/apex/` (ustawienia, koledzy, mapa, dzienniki, kopie tras).

Granice zaufania: (1) przeglądarka operatora → Stacja: PIN i sesja; (2) tablet → Stacja: klucz aplikacji; (3) kolega z internetu →
serwer map: klucz kolegi; (4) Stacja → agent / Ekipa / dodatek / GitHub: odpowiedzi tych usług są traktowane jako niezaufane dane.

## 2. Bezpieczeństwo

**Logowanie i sesje.** PIN (4–12 cyfr) zapisany jako PBKDF2-SHA256 (200 000 iteracji, sól), nigdy jawnie. Sesja: losowy token
(nagłówek `X-Sesja`, w przeglądarce w `sessionStorage`), ważna 12 h, trzymana tylko w pamięci procesu (restart = ponowne logowanie),
najwyżej 20 naraz. Błędny PIN: narastająca blokada adresu (od 4. błędu) oraz limit 20 błędów na 10 min z całej sieci (HTTP 429).
Logowania są sprawdzane pojedynczo (równoległe próby nie omijają licznika). `POST /api/apex/wyloguj` kasuje sesję na serwerze.
Zmiana PIN-u wymaga dotychczasowego PIN-u i wylogowuje pozostałe urządzenia; błędny dotychczasowy PIN liczy się do limitu prób.

**Żądania z obcych stron (CSRF).** Każde żądanie zmieniające stan z nagłówkiem `Origin` innym niż adres Stacji dostaje 403.
Sesja jest w nagłówku, nie w ciasteczku, więc obca strona i tak jej nie wyśle; kontrola `Origin` chroni też adresy bez sesji
(pierwszy PIN, logowanie).

**Sieć.** Panel i `/api/aktualizuj` odpowiadają tylko adresom prywatnym; żądanie ze śladem pośrednika (`X-Forwarded-For` itp.) = 403.
`POST /api/aktualizuj` (restart usługi) wymaga sesji (do 1.6 nie wymagał niczego).

**Sekrety.** Klucze (TomTom, HERE, Google, Ekipa, dodatek, aplikacji) są tylko w `ustawienia.json` (prawa 0600) i wychodzą wyłącznie
przez `GET /api/apex/sekrety` (sesja) oraz konfigurację tabletu (klucz aplikacji). Nie ma ich w stanie, diagnostyce ani w błędach.
Nieprzewidziany wyjątek: klient dostaje ogólne „błąd wewnętrzny” (500), do dziennika usługi trafia typ wyjątku i miejsce w kodzie,
bez treści wyjątku.

**Walidacja API.** Zły JSON, JSON niebędący obiektem, ucięte ciało = 400; ciało ponad limit = 413; zła liczba = 400; nieznana
operacja albo region = 400. Ścieżki plików są dopasowywane wzorcem (bez `..`). Nagłówki odpowiedzi: `X-Content-Type-Options: nosniff`,
`Referrer-Policy: no-referrer`, `Cache-Control: no-store`, a strona panelu ma `Content-Security-Policy` (tylko własne źródła).

## 3. Kontrakt z agentem map

Odczyt: `GET <agent>/status.json` (i inne pliki JSON). Stacja nie podąża za przekierowaniami, wymaga obiektu JSON z polem `status`,
ogranicza rozmiar i czas. Każdy inny wynik to opisany błąd („nie odpowiada”, „HTTP n”, „zły JSON”).

Polecenia: `POST <agent>/akcja` i `/profil` (formularz). Agent odpowiada stroną HTML; **potwierdzeniem jest wyłącznie HTTP 200 (albo 202 dla pracy
w tle) z komunikatem w `<p id=komunikat><b>…</b></p>` (starszy agent: `<p><b>…</b></p>`)**:

| Rodzaj | Wymagany komunikat | Przykład odmowy (też HTTP 200) |
|---|---|---|
| operacje budowy i publikacji | zaczyna się od „Zlecono” | „Nieznana operacja.”, „Publikacja wymaga zaznaczenia potwierdzenia.” |
| profil regionu | „Profil … zapisany” | „Profil niezapisany: …” |
| harmonogram, parametry, podpis, zatrzymaj, wznów, wysyłka na tablet, usuwanie budów, sprzątanie | dowolny komunikat przy 200; 400/403/404/409 = odmowa z powodem | |

Przekierowanie (3xx), strona bez komunikatu, błąd HTTP i brak odpowiedzi to zawsze błąd pokazany operatorowi. Profil jest zapisywany
w Stacji dopiero po przyjęciu przez agenta. „Zlecono” oznacza przyjęcie zlecenia, nie wykonanie: wynik widać w `status.json`.

### Bramka publikacji (odmowa przy braku potwierdzenia)

`POST /api/apex/mapy-akcja` z `op=publikuj` przechodzi tylko, gdy świeżo odczytany `status.json` mówi jawnie wszystko naraz:

1. `status == "gotowa_do_publikacji"`,
2. `region` równy regionowi z żądania,
3. `bramka_publikacji.dozwolone === true` (dokładnie logiczne `true`) i `bramka_publikacji.tryb` inny niż `integracja`,
4. żaden wpis `bramki[]` nie ma stanu `blad` / `fail` / `zablokowane` i każdy wpis jest obiektem,
5. `paczka.sha256` to 64 znaki szesnastkowe.

W każdym innym przypadku (agent nie odpowiada, zły JSON, starszy agent bez pola `bramka_publikacji`, inny region, brak sumy)
Stacja odpowiada 409 z powodem i nic nie wysyła do agenta. Nie ma przełącznika, który to omija. Do agenta idzie dodatkowo pole
`sha256` (która paczka przeszła bramkę).

**Zmiana względem 1.6:** agent bez pola `bramka_publikacji` wcześniej publikował; teraz dostaje odmowę.

### Strona agenta (lokalne-ai, `studio/bin/apex_mapy_bramka.py`, 24.12)

Agent ma własną bramkę, niezależną od Stacji, i obowiązuje ona każdego zlecającego (Stacja, strona panelu, Terminal):

- `status.json` przy stanie `gotowa_do_publikacji` (stary generator) zawiera `bramka_publikacji` = `{tryb: "publikacja", dozwolone,
  powody[], sha256, zakres: "szybka", sprawdzono}` i `bramki[]` (kontrole: `budowa`, `wpis`, `pliki`). Kontrola szybka sprawdza
  znaczniki kroków, wpis paczki oraz obecność i rozmiary plików wydania. W innych stanach pola nie ma.
- `POST /akcja` z `op=publikuj` wymaga pola `sha256` równego sumie gotowej paczki i zgody bramki; inaczej HTTP 409 z powodem.
- Proces agenta przed wysłaniem czegokolwiek na GitHub robi kontrolę pełną (sumy SHA-256 każdego pliku i całości).
- Nieudane wysłanie nie kasuje gotowej paczki: stan wraca do `gotowa_do_publikacji` z opisem w polu `blad`.
- `status.json` ma `wygenerowano` (czas tej odpowiedzi; `zmieniono` to czas ostatniej zmiany stanu). Nieczytelny plik stanu daje
  `status: "blad"` i `stan_pliku: "nieczytelny"` zamiast `bezczynny`.

Paczek generatora mapgen (GRAPH2) agent nadal nie publikuje; ich bramka pochodzi ze `stan.json` generatora.

## 4. Diagnostyka (`GET /api/apex/diagnostyka`, `?teraz=1` wymusza świeże sprawdzenie)

Każda usługa: `id`, `nazwa`, `status`, `zrodlo` (skąd wiadomo), `sprawdzono` (kiedy), `wiek_s` (wiek danych), `komunikat`,
`dostepna` (czy odpowiada), `blad`, `trwalo_ms`. Do tego `podsumowanie`, `z_pamieci`, `wiek_s` całego wyniku.

| Stan | Znaczenie |
|---|---|
| OK | sprawdzone teraz i działa |
| DEGRADED | odpowiada, ale z problemem (np. zły klucz, stara mapa, ostatnia operacja agenta zakończona błędem) |
| ERROR | nie działa albo odpowiada bzdurą |
| UNKNOWN | nie da się sprawdzić albo dane są stare; to nie jest „działa” |
| DISABLED | świadomie nieskonfigurowane |

Usługi: `stacja`, `aktualizator`, `tablet`, `agent_map`, `katalog`, `mapa_stacja`, `mapy_koledzy`, `koledzy`, `ekipa`, `dodatek`,
`silnik_map`, `korki_tomtom`, `korki_here`, `paliwo_google`. Zasady: sam otwarty port to UNKNOWN, nie OK; klucz TomTom/HERE/Google
ustawiony to UNKNOWN (Stacja nie zużywa limitu, żeby go sprawdzić); tablet jest OK tylko przy świeżym kontakcie; kontrola, która nie
zdąży w 9 s albo sama się wywróci, daje UNKNOWN. Wynik jest pamiętany 15 s i wtedy oznaczony `z_pamieci`.
Starszy `GET /api/apex/uslugi` zostaje bez zmian.

## 5. Zapis danych, awarie, odtwarzanie

- Każdy zapis: plik tymczasowy, `fsync`, podmiana, `fsync` katalogu. Przerwany zapis zostawia poprzedni plik w całości.
- Brak miejsca albo błąd dysku: HTTP 507 z komunikatem „Nic nie zostało zmienione”.
- `ustawienia.json` i `koledzy.json` mają kopię ostatniej dobrej wersji (`.bak`). Plik uszkodzony albo usunięty przy istniejącej
  kopii jest odtwarzany z niej, uszkodzony zostaje obok jako `.uszkodzony-<czas>` (nic nie jest kasowane), a diagnostyka pokazuje
  ostrzeżenie do restartu.
- Plik uszkodzony bez kopii: Stacja odpowiada 503 i **nie** wraca do „pierwszego uruchomienia” (inaczej każdy w sieci mógłby
  ustawić własny PIN).
- Zmiany ustawień są wykonywane pojedynczo (równoległe zapisy nie gubią pól).
- Start po przerwaniu: usuwa niedokończone pobieranie mapy i pliki tymczasowe, dokańcza przerwaną podmianę mapy (manifest).
- Pobieranie mapy: wznawiane po zerwaniu, sprawdzane sumą SHA-256, stara mapa zostaje do udanej podmiany.
- Aktualizator nie restartuje usługi w trakcie pobierania mapy ani dużego transferu (`/api/stan` → `zadanie`), czeka do 30 min.

**Ręczne odtwarzanie (w kontenerze, jako root).** Przy 503 „plik ustawień uszkodzony”: `systemctl stop stacja`, przywróć
`/var/lib/stacja/apex/ustawienia.json` z kopii kontenera (vzdump) albo z `ustawienia.json.bak`, `systemctl start stacja`.
**Zapomniany PIN:** zatrzymaj usługę, usuń z `ustawienia.json` pole `pin` (reszta zostaje), usuń `ustawienia.json.bak`, uruchom
usługę i od razu ustaw nowy PIN na stronie.

## 6. Zmiany API w 1.7

| Adres | Zmiana |
|---|---|
| `GET /api/apex/diagnostyka` | nowy (sesja) |
| `POST /api/apex/wyloguj` | nowy |
| `POST /api/apex/pin` | przy zmianie wymaga pola `stary` |
| `POST /api/aktualizuj` | wymaga sesji i sieci domowej |
| `POST /api/apex/mapy-akcja` (`publikuj`) | bramka z p. 3; odpowiedź mówi „agent przyjął zlecenie”, nie „opublikowano” |
| `POST /api/apex/mapy-profil` | błąd, gdy agent nie potwierdził; `pola` musi być listą |
| `GET /api/stan` | `zadanie` podaje prawdziwe zajęcie (wcześniej zawsze `null`) |
| `GET /api/apex/mapy` | dodatkowo `sprawdzono`, a przy błędzie agenta `agent_blad` z powodem |
| wszystkie POST | zły JSON = 400 (wcześniej traktowany jak puste ciało) |

API tabletu (`/api/nav/apex/*`) i kolegów (`/m/*`) bez zmian kształtu. Dane z 1.6 działają bez migracji.

## 7. Testy

```
for t in tests/test_stacja_17.py tests/test_apex.py tests/test_stacja_wyglad.py tests/test_stacja_aktualizacja.py tests/test_apex_paczka.py; do python3 $t; done
NODE_PATH=$(npm root -g) python3 tests/test_stacja_17_przegladarka.py     # Chromium (Playwright); bez niego test jest pomijany
```

Wszystko działa w katalogach tymczasowych, z atrapami agenta, katalogu, Ekipy i dodatku; nie dotyka działającej Stacji ani internetu.

## 8. Wdrożenie i wycofanie

Wdrożenie: scalenie gałęzi do `main` w Forgejo (Mac, po słowie Adriana); aktualizator pobiera kod w ciągu godziny i, ponieważ
zmienił się `instaluj.sh`, uruchamia instalator ponownie (odświeża jednostki systemd). Po wdrożeniu: zalogować się ponownie
(sesje znikają przy restarcie), sprawdzić kartę „Stan usług”.
Wycofanie: `git revert` commita scalającego w `main`; dane nie wymagają cofania (pliki `.bak` są ignorowane przez 1.6).

## 9. Znane ograniczenia

1. Publikacja ze Stacji wymaga agenta map z bramką (lokalne-ai, zmiana z 24.12). Ze starszym agentem Stacja 1.7 odmawia publikacji,
   więc obie zmiany wdraża się razem, agent pierwszy. Paczek mapgen agent sam nie publikuje.
2. Pierwszy PIN może ustawić każdy w sieci domowej, zanim zrobi to właściciel (tylko świeża instalacja).
3. Ruch w sieci domowej jest po HTTP, nie HTTPS.
4. Brak listy dozwolonych nazw hosta (atak „DNS rebinding” ograniczają: sesja w nagłówku i kontrola `Origin`).
5. Podgląd mapy (`podglad.html`) ładuje bibliotekę MapLibre z zewnętrznego CDN i nie ma CSP.
6. Publiczny `/m/join` ma jeden wspólny limit prób: obcy może czasowo zablokować dołączanie kolegów.
7. Ważności kluczy TomTom, HERE i Google Stacja nie sprawdza (stan UNKNOWN).
8. Stacja nie używa jeszcze pola `wygenerowano` agenta; ostrzega tylko, gdy stan „w toku” nie zmienia się od wielu godzin.
9. Wymiana kodu kolegi trzyma blokadę listy na czas wywołania dodatku (do 10 s).
10. Nie sprawdzone na: działającym LXC 140, prawdziwym agencie, tablecie T797, Safari iOS i panelu HA.
