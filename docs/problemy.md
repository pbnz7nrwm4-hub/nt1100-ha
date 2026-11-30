# Gdy coś nie działa

Najpierw: panel dodatku → **Motocykl**. Karty „Wersje oprogramowania”, „Skrzynka”,
„Dodatek Home Assistant” i „Ekran i mapa” pokazują większość przyczyn kolorem kropki.
Dziennik dodatku: Ustawienia → Dodatki → NT1100 Jazdy → **Dziennik**.

| Objaw | Najczęstsza przyczyna | Co zrobić |
|---|---|---|
| Jazdy nie przychodzą do HA | skrzynka nie łączy się z Wi-Fi albo ma zły klucz | w dzienniku dodatku szukaj „Odrzucono: zly klucz” → przepisz klucz z panelu (Ustawienia → Połączenie ze skrzynką) do skrzynki |
| Jazda przychodzi tylko w domu | brak adresu spoza domu albo hotspot za słaby | Ustawienia skrzynki → Wysyłka; Ustawienia dodatku → „Kopia surowego zapisu przez hotspot” (próg prędkości) |
| „plik dotarł niepełny albo uszkodzony” | przerwane połączenie | nic – skrzynka wyśle ponownie przy następnym połączeniu |
| Brak urządzenia NT1100 w HA | nie działa Mosquitto albo zły login | panel → Motocykl → „Encje w Home Assistant (MQTT)” pokazuje powód; bez MQTT czujniki `sensor.nt1100_*` i tak są ustawiane |
| Brak powiadomienia po jeździe | nie wybrano telefonu | Ustawienia → Powiadomienie po jeździe; dziennik: „Powiadomienie nieudane” |
| Trasy się nie liczą | silnik tras wyłączony albo w przebudowie | Motocykl → Ekran i mapa pokazuje etap przebudowy; w kontenerze `systemctl start nt1100-trasy` |
| Mapa w panelu pusta | brak internetu w przeglądarce i brak kafelków z kontenera | poczekaj na koniec budowy mapy w kontenerze (raz w miesiącu, ok. 1–2 h) |
| Ekran 5": „Szukam GPS…” | ekran pod dachem albo GPS dopiero startuje | wyjedź pod niebo, pierwsza pozycja może zająć kilka minut |
| Ekran 5": brak danych silnika | skrzynka nie nadaje (ok. 20 s po zapłonie) albo ma starsze oprogramowanie niż 1.4.4 | włącz zapłon; ekran i tak prowadzi na własnym GPS |
| Ekran 5": brama „stan nieznany” | brak połączenia z dodatkiem albo nie ustawiono encji | Ustawienia → Planowanie i dom → Brama / Garaż; poza domem potrzebny hotspot |
| Ekran 2,8": „brak skrzynki” | skrzynka wyłączona albo ekran za daleko | włącz zapłon; ekran szuka skrzynki 20 s po włączeniu |
| Ekran nie pobiera trasy | ekran nie ma Wi-Fi (dom / hotspot) | Menu → Ustawienia Wi-Fi; na iPhonie włącz „Maksymalizuj zgodność” hotspotu |
| Ekran pokazuje starą wersję | aktualizacja tylko w domu i przy ładowaniu | zakładka Menu (2,8": przytrzymaj ekran → Menu) → Sprawdź wersję → Aktualizuj |
| „Zgodność z planem” przy jeździe bez planu | (naprawione w 1.5.14) | – |
| Ekran zginął albo ktoś zna jego klucz | klucz ekranu jest w jego ustawieniach | Ustawienia → Połączenie ze skrzynką i ekranem → Nowy klucz ekranu + „Ekran tylko z własnym kluczem” |
| Korki nie działają | brak klucza TomTom | Ustawienia → Ustawienia nawigacji → klucz TomTom |

Czego nie robić: nie podłączać zasilania z gniazda diagnostycznego (pin stałego zasilania),
nie usuwać ręcznie plików w `share/nt1100` przy włączonym dodatku.

## Silnik tras w kontenerze 100: odporność (30.11, po audycie)

- **Aktualizacja grafu nie rusza działającego grafu przed sukcesem:** import idzie do `dane/graf.nowy` (config na czas importu: `config.import.yml`), po sukcesie `graf` → `graf.stary`, `graf.nowy` → `graf`. Przerwany import (OOM, restart kontenera) zostawia `graf.nowy` do skasowania, a `graf` bez zmian.
- **Sterta serwera 4 GB (było 5–6), import 5 GB osobno:** `PAMIEC` (serwer) i `PAMIEC_IMPORT` (import z LM) w `obszar.env`; unit ma `-XX:+ExitOnOutOfMemoryError` (zawieszony przez OOM proces wstaje od nowa) i dziennik GC `/var/log/nt1100-gc.log` (3 × 5 MB). **Na żywym kontenerze trzeba to wdrożyć ręcznie:** w `/opt/nt1100-trasy/obszar.env` zmienić `PAMIEC=5g` na `PAMIEC=4g` i dodać `PAMIEC_IMPORT=5g`, w jednostce `nt1100-trasy.service` dopisać oba parametry JVM, `systemctl daemon-reload && systemctl restart nt1100-trasy`. Bez `PAMIEC_IMPORT` import użyje `PAMIEC` i może zabraknąć pamięci.
- **Serwer map: Range (206/416) dla `/apex/map.zip` i `kafelki.pmtiles`, timeout gniazda 60 s, zerwane połączenia nie dają tracebacka w dzienniku.**

## Silnik tras: wdrożenie poprawek 1.7.17 na żywym kontenerze 100

- `zdrowie.sh` jest kopiowany do `bin/` przez samoaktualizację, ale **wpis crona trzeba dodać ręcznie** (instalator robi to tylko przy nowej instalacji): `echo '* * * * * root /opt/nt1100-trasy/bin/zdrowie.sh' >> /etc/cron.d/nt1100-trasy`.
- **`urban_density`**: `config.yml` z 1.7.17 (encoded value + `graph.urban_density.threads: 2`) wchodzi do użytku razem z nowym grafem (krok 5 aktualizuj.sh). Sprawdzone importem próbki (Beskidy) na GraphHopper 10.0 w kontenerze; **pełny import Polski z tym encoded value nie był jeszcze uruchomiony** (czas i pamięć mogą wzrosnąć; rollback działa, graf poprzedni zostaje do sukcesu).
- GraphHopper 10.0 nie zna `motorcycle_access` (test: „Unknown encoded value”), więc `motorcycle=no` wymaga GraphHopper 11.
