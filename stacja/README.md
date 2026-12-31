# Stacja – serwer aplikacji Apex

Strona w sieci domowej i serwer dla aplikacji Apex (tablet z Androidem): wersje APK, klucze, koledzy, mapy, trasy, podgląd mapy.
Działa w kontenerze „aplikacje” (port 8990).

**1.5.1:** zakładki Stan / Mapy / Ustawienia / Koledzy / Uwagi, panel „Mapy” z paskiem postępu i listą kroków budowy, klucze w zwijanych grupach, potwierdzenia przy „Zapisz” klucz aplikacji i „Zbuduj”, polskie komunikaty błędów, odświeżanie nie kasuje wybranego pliku APK.

**1.5.0:** projekt ekranu Tab5 został zamknięty (28.11.2026), więc zniknęły: wgrywanie esptoolem, „Ratuj ekran”, nagrywanie dziennika
z USB, dzienniki i historia Tab5, budowy firmware z GitHuba, klucz do budów (`stacja-klucz`), grupa `dialout` i esptool w środowisku
usługi. Strona główna `/` przekierowuje na `/apex`. „Zaktualizuj teraz” i ostrzeżenie aktualizatora są teraz na dole strony `/apex`.
`/api/stan` zostaje lekki (`{"wersja_stacji", "zadanie": null, "aktualizacja"}`): aktualizator czeka na `"zadanie": null` przed restartem.
Na serwerze zostają bez zmian (to nie jest kod, sprząta się je osobno i tylko po decyzji Adriana): dane Tab5 w `/var/lib/stacja`
(budowy, dzienniki, historia.jsonl), `/etc/stacja/github_token`, skrypt `stacja-klucz`, `/opt/stacja-venv` z esptool, ustawienia USB w
`/etc/pve/lxc/140.conf` i węzły `/var/lib/stacja-usb`.

## Instalacja (w kontenerze, jako root)

Na serwerze Proxmox najpierw `pct enter 140` (znak zachęty `root@kronika`), dopiero potem polecenia poniżej.

```
apt-get update && apt-get install -y curl   # świeży Debian w kontenerze nie ma curl
curl -fsSL https://raw.githubusercontent.com/pbnz7nrwm4-hub/nt1100-ha/main/stacja/instaluj.sh -o /root/stacja.sh && bash /root/stacja.sh 8990
```

Instalator zakłada użytkownika `stacja`, kod w `/opt/stacja`, środowisko Pythona w `/opt/stacja-venv`, dane w `/var/lib/stacja`,
usługę `stacja` i sprawdzanie aktualizacji kodu co godzinę. Ponowne uruchomienie zostawia dane i ustawienia.

Na dole strony `/apex` jest **„Zaktualizuj teraz”** (Stacja zostawia znacznik, jednostka `stacja-aktualizacja.path` uruchamia aktualizację).
Gdy zmieni się sam instalator, aktualizator uruchamia go ponownie, więc konsola nie jest potrzebna.

Testy bez serwera: `python3 -m unittest discover -s tests` (m.in. `tests/test_stacja_aktualizacja.py`, `tests/test_apex.py`).

## Apex – serwer aplikacji nawigacji na Androida (od 1.2.0)

Strona `/apex` (strona główna Stacji przekierowuje na nią) i adresy `/api/nav/apex/…` dla tabletu. Tylko sieć domowa (żądanie
z adresu spoza sieci prywatnej albo ze śladem serwera pośredniego, np. tunelu, dostaje 403); dostęp spoza domu osobno.

**Pierwsze uruchomienie:** otwórz `/apex`, ustaw PIN (4–12 cyfr), w „Klucze” kliknij „Generuj nowy” (klucz aplikacji) i wklej
klucz TomTom, potem „Pokaż” przy kluczu aplikacji i wpisz go na tablecie (Apex → Ustawienia → Połączenia, razem z adresem Stacji).
Klucze i skrót PIN-u leżą tylko w `/var/lib/stacja/apex/ustawienia.json` (0600), nigdy w repozytorium, logach ani w stanie strony.

**Wgrywanie wersji:** pobierz artefakt `nt1100-debug` z GitHub Actions, rozpakuj ZIP i wgraj `app-debug.apk`. Stacja odczytuje
pakiet, `versionCode` i `versionName` z pliku; odrzuca inny pakiet niż `pl.nt1100` oraz `versionCode` nie większy od najnowszego
(Android nie zaktualizuje do niższej; „wymuś” tylko świadomie). Gdy wersji nie da się odczytać, wpisz ją ręcznie (też z „wymuś”).
Nowo wgrana wersja jest bieżąca; „Ustaw jako bieżącą” cofa wydanie. Usunięcie: z potwierdzeniem, bieżącej i jedynej wersji tylko z ostrzeżeniem.

**Kontrakt (nagłówek `X-Klucz`, brak/zły = 401):** `GET …/app/manifest.json` (`versionCode`, `versionName`, `bytes`, `sha256`; 404 gdy
brak wersji), `GET …/app/apex.apk` (Range: 206/416), `GET …/config` (`{"tomtomKey": …}`), `POST …/log` (tekst albo zip do 5 MB,
nazwa z datą i wersją z `User-Agent: Apex/<wersja>`), `POST …/route.ntr` (501). Dzienniki: `/var/lib/stacja/apex/dzienniki/`
(ostatnie 200), w GUI podgląd i pobranie. Pliki wersji: `/var/lib/stacja/apex/wersje/<versionCode>/` (kopia katalogu danych Stacji
obejmuje je razem z resztą).

## Źródło kodu: Forgejo (od 1.2.1)

Kod Stacji pochodzi z Forgejo (źródło prawdy); GitHub jest lustrem. Adres Forgejo jest prywatny, więc nie ma go w repozytorium:
na kontenerze (`pct enter 140`) uruchom `stacja-zrodlo <adres repozytorium> <adres certyfikatu CA>`, potem wklej klucz tylko do odczytu
(Enter = bez klucza). Polecenie sprawdza, czy da się pobrać gałąź `main`; jeśli nie, przywraca poprzednie źródło. Zapisuje
`/etc/stacja/zrodlo`, `zrodlo_ca`, `zrodlo_klucz` (klucz nie trafia do argumentów procesów ani do repozytorium) i uruchamia instalator.
`stacja-zrodlo` bez argumentów wraca do GitHuba. Instalacja pierwsza (jeszcze bez polecenia) i tak idzie z GitHuba.

## Uwagi od kolegów i stan mapy (od 1.3.0)

Zakładka „Uwagi” w `/apex` (za PIN-em) pokazuje uwagi wysłane z aplikacji do serwisu Ekipy w tym samym kontenerze
(domyślnie `http://127.0.0.1:8765`, zmiana: `STACJA_EKIPA_URL`): tekst, kto, wersja, mapa, urządzenie i zrzuty. Zrzuty pobiera Stacja,
więc przeglądarka nie zna klucza Ekipy. „Załatwione” i „Wróć do nowych” zapisują stan tylko w Stacji (serwis Ekipy niczego nie traci).
Klucz administratora Ekipy (`EKIPA_ADMIN` z pliku env serwisu) wpisujesz w „Klucze”; leży w pliku 0600 jak pozostałe.
Sekcja „Mapa dla kolegów” pokazuje datę i rozmiar najnowszej paczki z silnika map (adres w „Klucze”); publikację w repozytorium pobierania
robi Mac – Stacja niczego nie wysyła i nie ma kluczy GitHuba.

## Dystrybucja APK ze Stacji wyłączona (od 1.3.1)

Aplikacja aktualizuje się z publicznej strony apex-pobieranie, więc serwowanie APK ze Stacji jest domyślnie wyłączone: `…/app/manifest.json` i
`…/app/apex.apk` odpowiadają 404, a wgrywanie jest zablokowane. Kod i wcześniej wgrane wersje zostają; w „Apex” przycisk
„Włącz dystrybucję APK ze Stacji” przywraca zapas. `…/config` (klucz TomTom) i `…/log` działają jak dotąd.

## Ustawienia aplikacji, kopia tras, ceny paliw, stan (od 1.4.0)

- **Ustawienia aplikacji:** lista pól (nazwa → tekst/liczba) w „Apex”; tablet dostaje je w `GET …/config` w polu `ustawienia`
  (razem z `tomtomKey` i `paliwo: true/false`). Nazwy pól ustala aplikacja.
- **Kopia tras i ulubionych:** `POST …/kopia` (JSON do 2 MB) zapisuje kopię, `GET …/kopia` zwraca najnowszą (404 gdy brak); zostaje 10 ostatnich,
  w GUI do pobrania.
- **Ceny paliw (Google Places New):** `GET …/paliwo?lat=&lon=&r=` (promień w m, do 50 km) odpytuje `places:searchNearby` z maską
  `places.fuelOptions` i zwraca stacje z cenami. Bez cache (warunki Google nie pozwalają przechowywać cen), z dobowym limitem zapytań
  (domyślnie 200, ustawiany) i licznikiem; pole `fuelOptions` należy do płatnego poziomu Enterprise + Atmosphere. Klucz tylko na Stacji. Przycisk
  „Test: ceny paliw w pobliżu” w „Klucze” pokazuje, czy Google daje ceny w Polsce – bez tego testu nie zakładaj, że działa.
- **Dziennik:** przy pliku tekstowym „Pokaż Claude” (liczba błędów, pierwsze błędy, końcówka do ok. 9 tys. znaków).
- **Stan usług:** Ekipa, silnik map, liczba zapytań Google dziś.

## Agent map (od 1.4.2)

W „Mapa dla kolegów” Stacja prowadzi do strony agenta map (adres w „Klucze”, nie w repozytorium) i pokazuje podgląd jego stanu z `status.json`
(adres w „Klucze”; wyświetla pola proste bez zgadywania ich znaczenia). Sterowanie (zbuduj, wstrzymaj, opublikuj po potwierdzeniu) zostaje
w aplikacji agenta; Stacja niczego nie duplikuje. Przyciski wołające API agenta z poziomu Stacji dojdą, gdy będzie opisane to API (klucz/PIN).

## 1.4.4: adresy poza domem w kodzie QR
Strona `/apex` → Klucze → „Poza domem”: adres dodatku z internetu (ten sam tunel Cloudflare, którym skrzynka wysyła jazdy z trasy) i opcjonalnie adres Stacji z internetu (tylko `https://`, bez ścieżki). Twój kod QR dostaje wtedy `aa=` i `ua=`; „Kod dla kolegi” to samo `apex://stacja?a=<dodatek z internetu>&ak=<klucz ekranu>` (bez klucza Stacji i TomToma) (kontrakt Apex: `apex://stacja?u&k&ua&a&ak&aa`); Apex sam wybiera adres domowy albo zewnętrzny.
Stacja sama pobiera z dodatku (1.7.6+) adres spoza domu i klucz TomTom: po zapisaniu adresu i klucza ekranu dodatku albo przyciskiem „Pobierz z dodatku” (`POST /api/apex/z-dodatku`).

## Koledzy: kod zaproszenia i mapy przez publiczny adres (1.4.9)
Osobny, malutki serwer tylko do map: `STACJA_MAPY_PORT` (domyślnie 8992, 0 = wyłączony; 8991 zajmuje Caddy z HTTPS Stacji), nasłuch `STACJA_MAPY_ADRES` (domyślnie 127.0.0.1).
Tailscale Funnel ma wskazywać na ten port (`tailscale funnel --bg 8992`), nigdy na port Stacji (8990) ani Caddy (8991: HTTPS Stacji dla tabletu w sieci domowej, przekazuje /api/nav/apex/* do 8990).
- `POST /m/join` `{"kod": "K7M2-9QXA"}` → `{"ok", "mk", "m", "aa", "ak"}`: kod z karty „Koledzy” (7 dni, jedno użycie) zamienia się na własny klucz do map (`mk`), publiczny adres map (`m`) oraz adres i klucz ekranu dodatku (`aa`, `ak`). Po 10 błędnych kodach w 10 minut: 429.
- `GET /m/manifest.json`, `GET /m/map.zip` (Range) z nagłówkiem `X-Klucz-Map: <mk>`; zły, odwołany albo brak = 401.
- Strona `/apex` → „Koledzy”: nowy kod, lista (stan, ostatnio, pobrania, MB), „Odwołaj”. Ustawienie adresu: „Wersje i klucze” → Adres map dla kolegów (`mapyUrlZew`).

## 1.6.0: nowy wygląd strony Apex („panel operatora”)

Sama strona (`www/apex.html`) i jedno pole w odpowiedzi `/api/apex/mapy` (`sha256` wydania z katalogu). Adresy API, klucze, PIN, kod QR i kontrakt aplikacji bez zmian.

- Cztery obszary: **Stan** (Przegląd, Tablet), **Mapy** (Przegląd, Zawartość, Źródła, Budowa, Wydania), **Ekipa** (Koledzy, Uwagi), **Ustawienia** (Połączenia, Usługi, Aplikacja, System).
  Menu z boku na komputerze, pasek ikon na tablecie, dolny pasek na telefonie. Każdy ekran ma własny adres (`/apex#budowa`), działa Wstecz.
- Motyw ciemny, jasny albo systemowy (Ustawienia → System). Bez zasobów z internetu.
- Parametry budowy: jeden zapis wszystkich zmian, szukanie, „tylko zmienione”, jawny wynik częściowy. Wpisane, niezapisane wartości przeżywają odświeżanie.
- Mapy → Przegląd: osobno paczka opublikowana, ostatnio zbudowana i ta na Stacji (rozmiar co do bajta, SHA-256, format grafu), „Bramki wydania” i „Źródła”.
  Stacja pokazuje tu tylko to, co poda agent map w `status.json`; czego nie poda, ma znacznik „brak danych” (nigdy zielony). Oczekiwane pola agenta:
  - `paczka.sha256`, `paczka.format_grafu` (np. `apex-map-d1-graph/2.0`),
  - `zrodla`: `[{"nazwa","rola","wersja","stan","sprawdzono"}]`, nazwy jak w `ZR_DOM` na stronie,
  - `bramki`: `[{"id","stan","przyczyna","raport"}]`, `id` z: `generator`, `dataset`, `poi`, `binaria`, `konsument`, `odbior`;
    `stan` z: `ok`, `ostrzezenie`, `blad`, `zablokowane`, `w_toku`, `oczekuje`, `nie_wykonano`, `nieznane`.
- Dodatkowe pola agenta: `paczka.podpisana`, `paczka.release_approval_id`, `paczka.integration_only`, `paczka.graph_generation_id`, `paczka.files_sha256`
  oraz `bramka_publikacji` `{"tryb": "integracja|publikacja", "dozwolone": bool, "powody": [..]}` (tak je pisze `mapgen.py` do `agent-status.json`).
- Publikacja: bramkę egzekwuje **serwer Stacji** (`Apex.bramka_publikacji_odmowa`, `POST /api/apex/mapy-akcja` z `op=publikuj` → 409 z powodami).
  Odmowa, gdy `bramka_publikacji.dozwolone` ≠ true, gdy którakolwiek z `bramki[]` ma stan `blad|fail|zablokowane`, albo gdy nie da się odczytać `status.json` agenta.
  Agent bez pola `bramka_publikacji` (starszy) nie jest ograniczany (zgodność wsteczna). Wymaga, by agent map na Macu dołączał `agent-status.json` do swojego `status.json`.
- Makieta na danych przykładowych: `python3 tests/stacja_demo/build_demo.py makieta.html`. Testy: `tests/test_stacja_wyglad.py`.
- Wycofanie: przywrócić poprzednie `stacja/www/apex.html` (jeden plik); dane, mapy i ustawienia w `/var/lib/stacja` nie są ruszane.

## Budowa z mapgen 2 (ekran Budowa, `generator: "mapgen"`)

Kontrakt: `mapgen/KONTRAKT.md` §3, §4, §7. Serwer przekazuje `status.json` agenta w całości (`/api/apex/mapy` → `agent`), więc nowe pola docierają bez zmian; strona
rysuje je tylko dla `generator == "mapgen"` (stary generator wygląda jak dotąd).

- Pola agenta: `budowa` (`id`, `start`, `kod_commit`), `postep.kroki[]` (`krok`, `nazwa`, `stan` = oczekuje/trwa/zrobiony/pominiety/blad, `s`, `oczekiwane_s`, `szczegol`),
  `zrodla`, `paczka.files_sha256`, `paczka.graph_generation_id`, `blad_szczegoly` (`etap`, `komunikat`, `ogon[]`), `dziennik_ogon[]`, `podpis` (`stan`, `komunikat`, `czas`).
- Nowe statusy: `czeka_na_podpis`, `zatrzymana`, `zatrzymywanie`. Nazwy etapów bierze z `kroki[].nazwa`, a gdy ich brak, z `KROKI_MG` (12 kluczy z kontraktu).
- Nowe polecenia `POST /api/apex/mapy-polecenie`: `budowa_zatrzymaj`, `budowa_wznow` (obok `podpisz`). Stacja sprawdza tylko ich obecność na liście `POLECENIA_AGENTA`.
- Przyciski: „Zbuduj mapę od zera” (`buduj_wymus`), „Wznów” (status `zatrzymana`/`blad` i istnieje `budowa`), „Zatrzymaj” (tylko `buduje`),
  „Podpisz paczkę” (tylko `czeka_na_podpis` albo `podpis.stan` = `blad`/`anulowano`, gdy paczka czeka). Zielone jest wyłącznie `podpis.stan == "podpisano"`.
- Etap 2 (§9.3): polecenia `tablet_wyslij`, `budowa_usun` (wymaga `id` zgodnego z `^\d{8}-\d{6}$` i `potwierdzam: true`; pole `id` przyjmowane
  tylko dla tego polecenia), `zasoby_sprzataj` (bez `potwierdzam` = na sucho, z odpowiedzi agenta Stacja wyciąga zdanie „Do zwolnienia …”).
  Na stronie: „Wyślij na tablet” (tylko `paczka.podpisana === true`, postęp i wynik z `tablet`), tabela „Budowy” z „Usuń” (potwierdzenie z ID;
  bez przycisku dla bieżącej/trwającej), wiersz „Dysk” z dwustopniowym „Posprzątaj zasoby”. Paczka z `integration_only` ma etykietę
  „podpisana, tylko na tablet” i nie trafia do „Wydania”; serwer odmawia publikacji przy `tryb == "integracja"`.
  Bez danych (`null`) nic nie jest zielone. Scenariusze: `mg_tablet`, `mg_tablet_trwa`, `mg_tablet_wyslano`, `mg_tablet_blad`.
- Cały tekst z agenta przechodzi przez `esc()`. Makieta ma scenariusze `mg_*`; test w przeglądarce: `node tests/stacja_demo/sprawdz_przegladarka.js makieta.html` (Playwright; uruchamia go też `tests/test_stacja_wyglad.py`, jeśli jest dostępny).

## 1.7.0: utwardzenie operacyjne

Bezpieczeństwo logowania i sesji, odmowa publikacji bez jawnej zgody bramki, potwierdzenia agenta zamiast „każda odpowiedź to sukces”,
zapis atomowy z kopią ustawień, karta „Stan usług” z pięcioma stanami. Pełny opis, kontrakty, odtwarzanie, testy i znane
ograniczenia: [DOKUMENTACJA-1.7.md](DOKUMENTACJA-1.7.md).

Co zauważy operator: zmiana PIN-u pyta o dotychczasowy; „Zaktualizuj teraz” działa tylko po zalogowaniu; po wygaśnięciu sesji strona
sama wraca do PIN-u; przycisk publikacji jest zablokowany z podanym powodem, gdy agent nie potwierdza gotowości paczki.

## 1.7.1: widoczny postęp wysyłki na tablet

Podczas „Wyślij na tablet” ekran Budowa odświeża się sam co ok. 20 s (było co 2 min). Sama wysyłka wymaga agenta map z obsługą
`tablet_wyslij` (lokalne-ai, 25.12); starszy agent odrzuca polecenie. Całą drogę od przycisku do tabletu sprawdza
`lokalne-ai/studio/bin/test_apex_mapy_tablet.py`.

## 1.8.0: „Aplikacja dla kolegów”

Karta w zakładce Stan (nad „Wersje APK ze Stacji”) pokazuje, jaką wersję mają koledzy, jaka jest bieżąca na Stacji i czy można ją wydać.
„Opublikuj … kolegom” najpierw pokazuje „Co nowego” i pyta o potwierdzenie; bez niego nic nie wychodzi.

- Stacja niczego nie wysyła na zewnątrz i nie ma kluczy GitHuba. Zleca Macowi (`op=aplikacja_publikuj` z kodem i sumą SHA-256 bieżącej wersji),
  a Mac publikuje własny plik z budowy o tej samej sumie: `lokalne-ai/studio/bin/apex_aplikacja.py`.
- Mac sprawdza 10 rzeczy (suma, plik, wersja, podpis, kontrola po budowie, commit, rozmiar, „Co nowego”, dostęp do kodu GPL-3.0, numer wyższy
  niż u kolegów). Brak odpowiedzi, stary panel albo inna suma to odmowa z powodem, nigdy zgoda.
- Kolejność na Macu: wydanie na GitHubie, pobranie z powrotem i porównanie sumy, dopiero potem `katalog.json`. Mapy w katalogu zostają bez zmian.
- Wydanej wersji nie cofa się; można wydać nowszą.
- `GET /api/apex/aplikacja-kolegow`, `POST /api/apex/aplikacja-opublikuj {versionCode, sha256, potwierdz: true}` (oba za PIN-em).
- Wymaga panelu Maca z 28.12.2026 lub nowszego. Testy: `tests/test_stacja_aplikacja.py`, cała droga: `lokalne-ai/studio/bin/test_apex_aplikacja.py`.

## 1.9.2: klucz dodatku tylko po szyfrowanym połączeniu (audyt N-03, N-04)

- Stacja pyta dodatek o dowód tożsamości i łączy się po TLS, zanim wyśle klucz ekranu (`dodatek_http.py`). Dotyczy pobierania ustawień z dodatku,
  liczników korków, diagnostyki i kluczy kolegów. Obce urządzenie pod tym adresem klucza nie dostanie.
- Wymaga dodatku 1.8.9 lub nowszego i klucza ekranu z co najmniej 12 znakami. Bez tego Stacja mówi wprost, co zrobić, i nic nie wysyła.
  Adres `https://` działa jak dotąd. Nic nie ustawiasz.
- Podgląd mapy ma biblioteki na Stacji (`www/bib`, MapLibre 5.24.1) i tę samą ochronę strony (CSP) co `/apex`; działa bez internetu.
- Testy: `tests/test_dodatek_http.py`, `tests/test_tozsamosc.py`, `tests/test_biblioteki_map.py`.

## 1.9.1: szyfrowane wejście dla Apex w sieci domowej (SEC-02)

- Port **8993** (TLS, własny certyfikat w `/var/lib/stacja/apex/tls`, powstaje sam przy pierwszym starcie) obsługuje tylko `/api/nav/apex/*`.
- `GET /api/nav/apex/tozsamosc?n=…` na 8990: dowód, że to ta Stacja, bez wysyłania klucza. Zasada działania: nagłówek `tozsamosc.py`.
- 8990 bez zmian: strona i Apex do 1.0.39 działają jak dotąd. Apex od 1.0.40 nie wysyła klucza po zwykłym http, więc Stację wdraża się pierwszą.
- Program `openssl` jest już w kontenerze (wymaga go pakiet ca-certificates), więc `instaluj.sh` się nie zmienia. Jego zmiana uruchamia instalację
  od nowa i kasuje z `stacja.env` linie dopisane ręcznie (`STACJA_EKIPA_URL`).
- `STACJA_PORT_TLS=0` wyłącza wejście. Sprawdzenie: `python3 tests/test_tozsamosc.py`.

## 1.9.0: „Planer” w ekranie Ekipa

Tu dodaje się osoby do planera tras (`https://ekipa.smartassistant.ovh/planer`): imię, jednorazowy link, z którego kolega ustawia swój PIN,
nowy link po zgubionym PIN-ie, cofnięcie linku i usunięcie osoby. PIN-u Stacja nie zna.

- Wymaga serwisu Ekipy z planerem i zmienną `EKIPA_ADRES` (nt1100-firmware, `tools/apex-ekipa`); starszy serwis daje czytelną odmowę.
- `GET /api/apex/planer`, `POST /api/apex/planer-dodaj|planer-link|planer-cofnij|planer-usun` (za PIN-em Stacji, klucz administratora Ekipy zostaje po stronie serwera).
