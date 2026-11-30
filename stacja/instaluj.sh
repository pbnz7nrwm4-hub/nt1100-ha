#!/bin/bash
# Stacja ekranu w kontenerze (Debian) – instalacja i aktualizacje. Jako root w kontenerze:
#   bash instaluj.sh [port_www]          (domyślnie 8990)
# Ponowne uruchomienie niczego nie psuje: zostawia dane, archiwum budów i klucz.
# Klucz do repozytorium budów (tylko do odczytu) wpisuje się osobno poleceniem: stacja-klucz
set -euo pipefail
PORT="${1:-8990}"
REPO=https://github.com/pbnz7nrwm4-hub/nt1100-ha
# 1.2.1: źródłem kodu jest Forgejo (GitHub to lustro). Adres, certyfikat i klucz Forgejo ustawia polecenie stacja-zrodlo
# (pliki w /etc/stacja, poza repozytorium – adres jest prywatny); bez nich Stacja pobiera z GitHuba jak dotąd.
[ -s /etc/stacja/zrodlo ] && REPO=$(head -n1 /etc/stacja/zrodlo)
gitz() {   # git z certyfikatem i kluczem Forgejo (klucz w środowisku, nie w argumentach procesu)
  ( [ -s /etc/stacja/zrodlo_ca ] && export GIT_SSL_CAINFO=/etc/stacja/zrodlo_ca
    if [ -s /etc/stacja/zrodlo_klucz ]; then
      export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=http.extraHeader GIT_CONFIG_VALUE_0="Authorization: token $(cat /etc/stacja/zrodlo_klucz)"
    fi
    git "$@" )
}
KOD=/opt/stacja
DANE=/var/lib/stacja
ENV=/etc/stacja/stacja.env

export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 python3-venv git curl ca-certificates tzdata >/dev/null

id stacja >/dev/null 2>&1 || useradd --system --home "$DANE" --shell /usr/sbin/nologin stacja
usermod -aG dialout stacja
mkdir -p "$DANE" /etc/stacja
chown -R stacja:stacja "$DANE"
chmod 750 "$DANE"
chown root:stacja /etc/stacja
chmod 750 /etc/stacja

if [ -d "$KOD/.git" ]; then
  git -C "$KOD" remote set-url origin "$REPO"
  gitz -C "$KOD" fetch -q --depth 1 origin main && git -C "$KOD" reset -q --hard origin/main
else
  gitz clone -q --depth 1 --branch main "$REPO" "$KOD"
fi

# esptool w osobnym środowisku (bez mieszania z pakietami systemu)
[ -x "$KOD-venv/bin/python" ] || python3 -m venv "$KOD-venv"
"$KOD-venv/bin/pip" install -q --upgrade pip >/dev/null
"$KOD-venv/bin/pip" install -q "esptool>=4.8,<6" >/dev/null

umask 027
cat > "$ENV" <<EOT
STACJA_KATALOG=$DANE
STACJA_PORT_WWW=$PORT
STACJA_ESPTOOL=$KOD-venv/bin/python -m esptool
STACJA_KLUCZ=/etc/stacja/github_token
TZ=Europe/Warsaw
EOT
chown root:stacja "$ENV"
umask 022

cat > /etc/systemd/system/stacja.service <<EOT
[Unit]
Description=Stacja ekranu (wgrywanie, demo, dzienniki)
After=network-online.target
Wants=network-online.target

[Service]
User=stacja
SupplementaryGroups=dialout
EnvironmentFile=$ENV
ExecStart=$KOD-venv/bin/python -u $KOD/stacja/stacja.py
Restart=always
RestartSec=5
NoNewPrivileges=true
ProtectSystem=strict
ReadWritePaths=$DANE
ProtectHome=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOT

# Wpisanie klucza bez pokazywania go na ekranie i bez zapisu w historii powłoki.
cat > /usr/local/sbin/stacja-klucz <<'EOT'
#!/bin/bash
set -euo pipefail
read -rsp "Wklej klucz GitHub (tylko do odczytu, repo z firmware) i naciśnij Enter: " K; echo
[ -n "$K" ] || { echo "Pusty – nic nie zmieniam."; exit 1; }
umask 027
printf '%s' "$K" > /etc/stacja/github_token
chown root:stacja /etc/stacja/github_token
chmod 640 /etc/stacja/github_token
systemctl restart stacja
echo "Zapisane. Stacja sprawdzi budowy za kilka sekund."
EOT
chmod 750 /usr/local/sbin/stacja-klucz
# pct enter daje PATH bez /usr/local (tylko /sbin:/bin:/usr/sbin:/usr/bin) – skrót w /usr/sbin
ln -sf /usr/local/sbin/stacja-klucz /usr/local/bin/stacja-klucz; ln -sf /usr/local/sbin/stacja-klucz /usr/sbin/stacja-klucz

# Wybór źródła kodu: stacja-zrodlo <adres repozytorium> [adres certyfikatu CA]; bez argumentów wraca do GitHuba.
cat > /usr/local/sbin/stacja-zrodlo <<'EOT'
#!/bin/bash
set -euo pipefail
cd /etc/stacja
if [ $# -eq 0 ]; then rm -f zrodlo zrodlo_ca zrodlo_klucz; echo "Źródło: GitHub (domyślne)."; exec bash /opt/stacja/stacja/instaluj.sh; fi
umask 027
cp -a zrodlo zrodlo.stare 2>/dev/null || true; cp -a zrodlo_ca zrodlo_ca.stare 2>/dev/null || true; cp -a zrodlo_klucz zrodlo_klucz.stare 2>/dev/null || true
printf '%s\n' "$1" > zrodlo
if [ -n "${2:-}" ]; then curl -fsSL "$2" -o zrodlo_ca; else rm -f zrodlo_ca; fi
read -rsp "Klucz do Forgejo (tylko odczyt; Enter = bez klucza): " K; echo
if [ -n "$K" ]; then printf '%s' "$K" > zrodlo_klucz; else rm -f zrodlo_klucz; fi
chown root:stacja zrodlo* 2>/dev/null || true; chmod 640 zrodlo*
G() { ( [ -s zrodlo_ca ] && export GIT_SSL_CAINFO=/etc/stacja/zrodlo_ca
        [ -s zrodlo_klucz ] && export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=http.extraHeader GIT_CONFIG_VALUE_0="Authorization: token $(cat zrodlo_klucz)"
        git "$@" ); }
if ! G ls-remote "$1" main | grep -q refs/heads/main; then
  echo "NIE DZIAŁA: nie mogę pobrać gałęzi main z tego adresu (adres, certyfikat albo klucz). Przywracam poprzednie źródło."
  for f in zrodlo zrodlo_ca zrodlo_klucz; do if [ -e $f.stare ]; then mv -f $f.stare $f; else rm -f $f; fi; done
  exit 1
fi
rm -f zrodlo.stare zrodlo_ca.stare zrodlo_klucz.stare
exec bash /opt/stacja/stacja/instaluj.sh
EOT
chmod 750 /usr/local/sbin/stacja-zrodlo
ln -sf /usr/local/sbin/stacja-zrodlo /usr/sbin/stacja-zrodlo

# Aktualizacja kodu: co godzinę z main; restart tylko, gdy zmienił się katalog stacja/ i nic się nie wgrywa.
cat > /usr/local/sbin/stacja-aktualizuj <<EOT
#!/bin/bash
set -euo pipefail
cd $KOD
$(declare -f gitz)
[ -s /etc/stacja/zrodlo ] && git remote set-url origin "\$(head -n1 /etc/stacja/zrodlo)"
PRZED=\$(git rev-parse HEAD:stacja)
INST=\$(git rev-parse HEAD:stacja/instaluj.sh)
gitz fetch -q --depth 1 origin main
git reset -q --hard origin/main
PO=\$(git rev-parse HEAD:stacja)
rm -f $DANE/aktualizuj
date '+%Y-%m-%d %H:%M' > $DANE/aktualizacja; chown stacja:stacja $DANE/aktualizacja
if [ "\$PRZED" != "\$PO" ]; then
  python3 -m py_compile stacja/stacja.py
  for i in \$(seq 1 60); do
    curl -fsS http://127.0.0.1:$PORT/api/stan 2>/dev/null | grep -q '"zadanie": null' && break
    sleep 10
  done
  # Zmienił się instalator (nowe usługi, uprawnienia): uruchamiam go ponownie, żeby nie trzeba było konsoli.
  if [ "\$INST" != "\$(git rev-parse HEAD:stacja/instaluj.sh)" ]; then exec bash $KOD/stacja/instaluj.sh $PORT; fi
  systemctl restart stacja
  echo "Stacja zaktualizowana"
fi
EOT
chmod 755 /usr/local/sbin/stacja-aktualizuj
cat > /etc/systemd/system/stacja-aktualizacja.service <<EOT
[Unit]
Description=Stacja ekranu – aktualizacja z repozytorium

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/stacja-aktualizuj
EOT
# Przycisk „Zaktualizuj teraz” na stronie: Stacja zapisuje plik-znacznik, a ta jednostka uruchamia aktualizację.
cat > /etc/systemd/system/stacja-aktualizacja.path <<EOT
[Unit]
Description=Stacja ekranu – aktualizacja na prośbę ze strony

[Path]
PathExists=$DANE/aktualizuj
Unit=stacja-aktualizacja.service

[Install]
WantedBy=multi-user.target
EOT
cat > /etc/systemd/system/stacja-aktualizacja.timer <<EOT
[Unit]
Description=Stacja ekranu – sprawdzanie aktualizacji co godzinę

[Timer]
# 1.0.8: zegar kalendarzowy zamiast „godzinę po ostatnim uruchomieniu” – nie zależy od historii jednostki,
# więc rusza także po instalatorze uruchomionym z samego aktualizatora
OnCalendar=hourly
OnBootSec=10min
RandomizedDelaySec=5min
Persistent=true

[Install]
WantedBy=timers.target
EOT

systemctl daemon-reload
rm -f "$DANE/aktualizuj"
# 1.7.14: dziennik systemowy krótko (dane z zapytań, np. współrzędne w logach silnika i pośredników, nie leżą tygodniami): 7 dni i 100 MB
mkdir -p /etc/systemd/journald.conf.d
cat > /etc/systemd/journald.conf.d/nt1100.conf <<JRN
[Journal]
MaxRetentionSec=7day
SystemMaxUse=100M
JRN
systemctl restart systemd-journald 2>/dev/null || true
systemctl enable -q stacja.service stacja-aktualizacja.timer stacja-aktualizacja.path
# 1.0.8: obie jednostki aktualizatora zawsze startowane od nowa (17.11 po aktualizacji zostały zatrzymane na 5 dni);
# restart zamiast start, bo instalator bywa uruchamiany z samego aktualizatora, a pliki jednostek właśnie się zmieniły
systemctl restart stacja-aktualizacja.timer stacja-aktualizacja.path
systemctl restart stacja.service
for j in stacja-aktualizacja.timer stacja-aktualizacja.path; do
  systemctl is-active --quiet "$j" || { echo "UWAGA: $j nie działa – Stacja nie będzie się aktualizować"; systemctl status "$j" --no-pager -n 5 || true; }
done
sleep 2
systemctl is-active --quiet stacja && echo "Stacja działa: http://$(hostname -I | awk '{print $1}'):$PORT" || { journalctl -u stacja -n 30 --no-pager; exit 1; }
[ -s /etc/stacja/github_token ] || echo "Brak klucza do budów. Wpisz go poleceniem: stacja-klucz"
ls /dev/ttyACM* /dev/serial/by-id/* 2>/dev/null || echo "Ekranu nie widać w kontenerze (USB do ustawienia na Proxmoxie)."
