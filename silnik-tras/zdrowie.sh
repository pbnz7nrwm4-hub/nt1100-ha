#!/bin/bash
# Sprawdzenie żywotności silnika tras (1.7.17, z crona co minutę). Restart tylko zawieszonego silnika: usługa „active”, ale /health milczy
# 3 kolejne minuty. Nie rusza usługi zatrzymanej celowo (przebudowa, aktualizuj.sh) ani świeżo uruchomionej (wczytywanie grafu trwa).
# `Restart=always` w jednostce podnosi tylko proces, który się zakończył; zawieszona JVM (GC thrash, deadlock) żyje dalej i nikt jej nie ruszał.
KAT=/opt/nt1100-trasy
LICZNIK=/run/nt1100-zdrowie.licznik
LOG=/var/log/nt1100-trasy.log
PROG=3            # kolejnych minut bez odpowiedzi
START_S=240       # tyle sekund po starcie usługi nie oceniamy (wczytywanie grafu LM)

curl -fs -m 5 http://127.0.0.1:8989/health >/dev/null && { echo 0 > "$LICZNIK"; exit 0; }
# usługa zatrzymana albo w restarcie (przebudowa, restart ręczny): nie ma czego ratować
systemctl is-active --quiet nt1100-trasy.service || { echo 0 > "$LICZNIK"; exit 0; }
# trwa aktualizacja/budowa (aktualizuj.sh trzyma blokadę): silnik bywa wtedy wyłączany i włączany
if [ -e /run/nt1100-aktualizuj.lock ] && ! flock -n /run/nt1100-aktualizuj.lock true 2>/dev/null; then echo 0 > "$LICZNIK"; exit 0; fi
od=$(date -d "$(systemctl show nt1100-trasy.service -p ActiveEnterTimestamp --value)" +%s 2>/dev/null || echo 0)
if [ "$od" -gt 0 ] && [ $(( $(date +%s) - od )) -lt "$START_S" ]; then echo 0 > "$LICZNIK"; exit 0; fi
n=$(( $(cat "$LICZNIK" 2>/dev/null || echo 0) + 1 ))
echo "$n" > "$LICZNIK"
if [ "$n" -ge "$PROG" ]; then
  echo "$(date '+%F %T') silnik tras nie odpowiada od $n minut (usługa aktywna): restart" >> "$LOG"
  echo 0 > "$LICZNIK"
  systemctl restart nt1100-trasy.service
fi
