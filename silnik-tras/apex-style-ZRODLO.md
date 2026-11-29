Style `apex-style-*.json` w tym katalogu są **generowane** przez `tools/apex/mkstyles.py` z repozytorium nt1100-firmware
(gałąź `claude/apex-ntn2-odczyt`, commit `cc99bc7`: styl zatwierdzony 28.11 + ciemniejsza obwódka dróg + parkingi, światła).
Nie edytuj ich ręcznie: zmień mkstyles.py i wygeneruj ponownie (`python3 tools/apex/mkstyles.py KATALOG`, pliki `style-*.json`
kopiuj jako `apex-style-*.json`).

29.11: po wygenerowaniu stylów uruchom `python3 silnik-tras/apex-style-dodatki.py` – dokłada warstwy z profilu map
(gruntowe, tunele, promy, znaki, szczyty, źródła; prefiks `dod-`).
