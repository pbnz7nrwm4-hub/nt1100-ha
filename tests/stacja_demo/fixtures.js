// Dane PRZYKŁADOWE do makiety i testów wyglądu Stacji. Nic tu nie pochodzi z prawdziwej Stacji; klucze są zmyślone.
(function(){
const WARSTWY=__WARSTWY__;
const kroki=(n)=>[["przygotowanie",300],["dane",1500],["core",9000],["kafle",5400],["kontrola",900],["podział na części",300]].map(([krok,o],i)=>({krok,oczekiwane_s:o,stan:i<n?"zrobiony":i===n?"trwa":"czeka",s:i===n?3900:o}));
const paczka={id:"polska",nazwa:"Polska",data:"2026-12-01",bytes:3645456589};
const budowa={skrypty_commit:"92c2e4c",skrypty_ref:"main",budynki:"uproszczone",profil_zamrozony:true,poi:["jedzenie","noclegi","paliwo","serwisy"],ciekawe:["zamki","punkty_widokowe"],drzewa_las_mb:280,drzewa_pas_m:60,dodatki:["adresy","powiaty","dem"],dodatki_wylaczone:["przystanki"]};
// mapgen 2 (KONTRAKT.md §3-4): 12 etapów; n = numer etapu bieżącego (1-12), ewentualnie 12 = wszystkie zrobione
const MGK=[["kontrola_wstepna","Kontrola wstępna",20],["osm","Pobranie OSM (Geofabrik)",600],["overture","Pobranie Overture",1800],["poi_snapshot","Snapshot POI",300],["graf_ir","Graf: IR i bramka",2400],["graf_emisja","Graf: emisja i kontrola",1500],["dem_wikipedia","Wysokości i Wikipedia",1200],["kafle","Kafle, granice, style",4000],["rdzen","Rdzeń: adresy, POI, wysokości",3000],["ciekawe","Ciekawe miejsca",900],["skladanie","Składanie paczki",600],["walidacja","Walidacja końcowej paczki",300]];
// etap 2: podpisana paczka integration_only + historia budów + dysk (te same dane w kilku scenariuszach)
function ETAP2(){return {paczka:{format_grafu:"apex-map-d1-graph/2.0",graph_generation_id:"gg-20261217-8d12f1",files_sha256:"3fa91c0be77d4a52c1d0e9b8a7f6e5d4c3b2a1908f7e6d5c4b3a29180716f5e4",podpisana:true,integration_only:true,bytes:5612345678,budowa:"20261217-210000"},
 podpis:{stan:"podpisano",komunikat:"Podpis zweryfikowany kluczem publicznym.",czas:"2026-12-18T09:41:00Z",budowa:"20261217-210000"},
 bramka_publikacji:{tryb:"integracja",dozwolone:true,powody:[]},decyzja:"paczka podpisana, gotowa do wysłania na tablet; nie jest przeznaczona do publikacji dla kolegów",
 budowy:[{id:"20261218-093153",stan:"blad",start:"2026-12-18T08:31:53Z",koniec:"2026-12-18T09:02:00Z",bytes:23456789012,biezaca:false,podpisana:false,zrodla:{osm:"2026-12-17"}},
  {id:"20261217-210000",stan:"zrobiona",start:"2026-12-17T20:00:00Z",koniec:"2026-12-18T01:30:00Z",bytes:61234567890,biezaca:true,podpisana:true,zrodla:{osm:"2026-12-16",overture:"2026-12-16.0"},files_sha256:"3fa91c0b",graph_generation_id:"gg-20261217-8d12f1"},
  {id:"20261210-010000",stan:"zatrzymana",start:"2026-12-10T00:00:00Z",bytes:null,biezaca:false,podpisana:false,zrodla:{}}],
 dysk:{wolne_bytes:212345678901,budowy_bytes:84691356902,zasoby_bytes:31234567890,do_zwolnienia_bytes:12300000000}}}
function mg(status,n,extra){const zak=status==="czeka_na_podpis"||status==="gotowa_do_publikacji";
 const kroki=MGK.map(([krok,nazwa,o],i)=>{const nr=i+1,done=zak||nr<n;const stan=done?(krok==="overture"&&!zak?"pominiety":"zrobiony"):nr===n?(status==="blad"?"blad":status==="zatrzymana"?"oczekuje":"trwa"):"oczekuje";
  return {krok,nazwa,stan,s:stan==="zrobiony"?Math.round(o*1.1):stan==="trwa"||stan==="blad"?1260:0,oczekiwane_s:o,szczegol:krok==="osm"&&nr<=n?"2,1 GB, 2026-12-16":stan==="pominiety"?"te same dane co w poprzedniej budowie":""}});
 return Object.assign({status,generator:"mapgen",wersja_kontraktu:2,region:"polska",aktualizacja:"2026-12-17T20:00:00Z",
  budowa:{id:"20261217-210000",start:"2026-12-17T20:00:00Z",kod_commit:"8d12f1a9c3e07b5d4f6a8b1c2d3e4f5a6b7c8d9e",katalog:"/Volumes/Mapy/budowy/20261217-210000"},
  postep:{procent:zak?100:Math.round((n-1)/12*100)+3,nr_kroku:n,"kroków":12,pozostalo_s:zak?0:9000,koniec:"01:30",kroki},
  zrodla:[{nazwa:"OSM (PBF)",wersja:"2026-12-16",stan:"ok",sprawdzono:"17.12 21:02"},{nazwa:"Overture Places",wersja:"2026-11-18.0",stan:"ok",sprawdzono:"17.12 21:12"}],
  paczka:{sha256:null,format_grafu:"apex-map-d1-graph/2.0",graph_generation_id:null,files_sha256:null,podpisana:false,integration_only:true},
  bramka_publikacji:{tryb:"integracja",dozwolone:false,powody:["brak podpisu"]},
  dziennik_ogon:["20:00:01 start budowy 20261217-210000","20:00:02 etap 1 kontrola_wstepna: ok","20:05:40 etap 2 osm: pobrano 2,1 GB","21:10:15 etap 5 graf_ir: compile_disk.py (41 mln węzłów)","21:10:16 uwaga: <i>niezamknięty znacznik</i>"],
  decyzja:status==="zatrzymana"?"zatrzymana na prośbę; wznów, aby dokończyć":status==="czeka_na_podpis"?"podpisz paczkę kluczem wydawcy":""},extra||{})}
const SC={
 buduje:{status:"buduje",region:"polska",paczka,budowa,postep:{procent:41,nr_kroku:3,"kroków":6,pozostalo_s:10200,koniec:"23:40",kroki:kroki(2),uwaga:"Czasy kroków to średnia z poprzednich budów."}},
 gotowa:{status:"gotowa_do_publikacji",region:"polska",paczka:{id:"polska",nazwa:"Polska",data:"2026-12-13",bytes:3650420736},decyzja:"zbudowano, czeka na publikację"},
 gotowa_dane:{status:"gotowa_do_publikacji",region:"polska",paczka:{id:"polska",nazwa:"Polska",data:"2026-12-13",bytes:3650420736,sha256:"5f1d0c9a77b2e4a1c0de3344aa019c5e8d2b6f7a9e1c3d5b7f90a1b2c3d4e5f6",format_grafu:"apex-map-d1-graph/2.0"},
  zrodla:[{nazwa:"OSM (PBF)",wersja:"poland-261212",stan:"ok",sprawdzono:"13.12 01:04"},{nazwa:"Overture Places",wersja:"2026-11-18.0",stan:"ostrzezenie",sprawdzono:"13.12 01:10"},{nazwa:"Wikipedia / Wikidata",wersja:"2026-12-01",stan:"ok",sprawdzono:"1.12 02:30"},{nazwa:"Graf tras (GRAPH2)",wersja:"apex-map-d1-graph/2.0",stan:"ok",sprawdzono:"13.12 04:50"}],
  bramki:[{id:"generator",stan:"ok",raport:"gen-20261213.json"},{id:"dataset",stan:"ok",raport:"graph2-ir.json"},{id:"poi",stan:"ostrzezenie",przyczyna:"niepełny cache Overture: 3 kafle z poprzedniego wydania",raport:"poi-quality.json"},{id:"binaria",stan:"nie_wykonano"},{id:"konsument",stan:"zablokowane",przyczyna:"brak raportu zgodności MAP–D1"}],
  bramka_publikacji:{tryb:"publikacja",dozwolone:false,powody:["konsument: brak raportu zgodności MAP–D1","binaria: nie_wykonano","odbior: brak zgody Adriana"]}},
 gotowa_ok:{status:"gotowa_do_publikacji",region:"polska",paczka:{id:"polska",nazwa:"Polska",data:"2026-12-16",bytes:3650420736,sha256:"7a3c11d2e90b4f5a6c8d1e2f3a4b5c6d7e8f9a0b1c2d3e4f5a6b7c8d9e0f1a2b",format_grafu:"apex-map-d1-graph/2.0",graph_generation_id:"gg-20261216-7a3c11",release_approval_id:"ADRIAN-20261216-MAPA-01",podpisana:true,integration_only:false},
  bramki:[{id:"generator",stan:"ok"},{id:"dataset",stan:"ok"},{id:"poi",stan:"ok"},{id:"binaria",stan:"ok",przyczyna:"potwierdzone ręcznie"},{id:"konsument",stan:"ok",przyczyna:"odczyt T797 PASS"},{id:"odbior",stan:"ok",przyczyna:"odbiór Adriana"}],
  bramka_publikacji:{tryb:"publikacja",dozwolone:true,powody:[]}},
 blad:{status:"blad",region:"polska",paczka,blad:"Krok „Mapa i graf tras” przerwany: zabrakło pamięci (limit 4,4 GB)."},
 bezczynny:{status:"bezczynny",paczka,ciekawe_miesiac:{status:"czeka_na_decyzje",uruchomiono:"2026-12-05 01:12",liczby:{wybrane:3492,do_miejsca_poi:812,wykluczonych_recznie:14},alarmy:["zamki: −24% względem poprzedniego miesiąca"],raport:"raport-2026-12.html"}},
 mg_buduje:mg("buduje",5,{}),
 mg_blad:mg("blad",5,{blad:"[graf_ir] bramka: 12 blokad",blad_szczegoly:{etap:"graf_ir",komunikat:"bramka 0 blokad niezaliczona: 12 blokad <b>R4.1</b>",ogon:["10:02:11 compile_disk: wczytano 41 mln węzłów","10:14:50 check-refs: brak węzła 123456 (way 987)","10:14:51 BLOKADA R4.1: 12 odwołań do brakujących węzłów <script>alert(1)<\/script>"]}}),
 mg_zatrzymana:mg("zatrzymana",5,{}),
 mg_czeka_podpis:mg("czeka_na_podpis",12,{paczka:{sha256:null,format_grafu:"apex-map-d1-graph/2.0",graph_generation_id:"gg-20261217-8d12f1",files_sha256:"3fa91c0be77d4a52c1d0e9b8a7f6e5d4c3b2a1908f7e6d5c4b3a29180716f5e4",podpisana:false,integration_only:false,bytes:3650420736}}),
 mg_haslo:mg("czeka_na_podpis",12,{paczka:{files_sha256:"3fa91c0be77d4a52c1d0e9b8a7f6e5d4c3b2a1908f7e6d5c4b3a29180716f5e4",podpisana:false},podpis:{stan:"czeka_na_haslo",komunikat:"",czas:"2026-12-17T09:30:00Z"}}),
 mg_podpisano:mg("gotowa_do_publikacji",12,{paczka:{format_grafu:"apex-map-d1-graph/2.0",graph_generation_id:"gg-20261217-8d12f1",files_sha256:"3fa91c0be77d4a52c1d0e9b8a7f6e5d4c3b2a1908f7e6d5c4b3a29180716f5e4",podpisana:true,integration_only:false},podpis:{stan:"podpisano",komunikat:"Podpis zweryfikowany kluczem publicznym.",czas:"2026-12-17T09:41:00Z"}}),
 // mapgen 2, etap 2 (KONTRAKT.md §9.2): podpisana paczka integration_only, wysyłka na tablet, historia budów, dysk
 mg_tablet:mg("gotowa_do_publikacji",12,Object.assign({tablet:{stan:"brak",budowa:"20261217-210000"}},ETAP2())),
 mg_tablet_trwa:mg("gotowa_do_publikacji",12,Object.assign({tablet:{stan:"trwa",budowa:"20261217-210000",plik:"/sdcard/Download/APEX-MAP-POLAND-GRAPH2-RC-20261217-210000.zip",procent:42,komunikat:"kopiuję na tablet: 2,4 GB z 5,6 GB",czas:"2026-12-18T10:02:00Z",tablet:"SM T797/R52N…EF"}},ETAP2())),
 mg_tablet_wyslano:mg("gotowa_do_publikacji",12,Object.assign({tablet:{stan:"wyslano",budowa:"20261217-210000",plik:"/sdcard/Download/APEX-MAP-POLAND-GRAPH2-RC-20261217-210000.zip",procent:100,komunikat:"wysłano na tablet SM T797/R52N…EF i sprawdzono sumę SHA-256",czas:"2026-12-18T10:09:00Z"}},ETAP2())),
 mg_tablet_blad:mg("gotowa_do_publikacji",12,Object.assign({tablet:{stan:"blad",budowa:"20261217-210000",procent:0,komunikat:"tablet nie zezwolił na debugowanie USB — potwierdź na ekranie tabletu <b>x</b>",czas:"2026-12-18T10:01:00Z"}},ETAP2(),
  {budowy:ETAP2().budowy.concat([{id:'"><img src=x onerror=alert(1)>',stan:"blad",biezaca:false,zrodla:{osm:"<i>z</i>"},bytes:null},null,"zle"])})),
 mg_podpis_blad:mg("czeka_na_podpis",12,{paczka:{files_sha256:"3fa91c0be77d4a52c1d0e9b8a7f6e5d4c3b2a1908f7e6d5c4b3a29180716f5e4",podpisana:false},podpis:{stan:"blad",komunikat:"zły klucz albo hasło",czas:"2026-12-17T09:35:00Z"}}),
 brak_agenta:null};
let scen="buduje";try{scen=sessionStorage.getItem("demoScen")||"buduje"}catch(e){}
const harmonogram={zadania:[{id:"budowa_nocna",nazwa:"Nocna budowa mapy",opis:"Buduje Polskę, gdy są nowe dane OSM albo zmieniła się zawartość.",wlaczone:true,dziala_teraz:false,termin:{typ:"noc",od:"01:00",do:"06:00"},nastepne:"2026-12-14T01:00:00+01:00",ostatnie:{start:"2026-12-13 01:02",wynik:"zbudowano",raport_id:"b-1213"}},
 {id:"ciekawe_miesiecznie",nazwa:"Odświeżanie ciekawych miejsc",opis:"Raz w miesiącu przelicza atrakcje z Wikipedii i Wikidata i pokazuje różnice do decyzji.",wlaczone:true,dziala_teraz:false,termin:{typ:"miesiac",dzien:5,godzina:"01:00",do:"06:00"},nastepne:"2027-01-05T01:00:00+01:00",ostatnie:{start:"2026-12-05 01:12",wynik:"czeka na decyzję"}}]};
const parametry={grupy:[
 {nazwa:"Automatyzacja",parametry:[{id:"auto",nazwa:"Samodzielne budowanie",typ:"przelacznik",wartosc:true,domyslna:false,kiedy:"od_razu",opis:"Agent sam zaczyna budowę w oknie nocnym, gdy są nowe dane. Wyłączone: budowa tylko po kliknięciu."},
  {id:"okno_od",nazwa:"Początek okna nocnego",typ:"tekst",wartosc:"01:00",domyslna:"01:00",kiedy:"od_razu",opis:"Najwcześniejsza godzina rozpoczęcia budowy. Budowa rozpoczęta w oknie może skończyć się po nim."},
  {id:"rezerwa_dysku",nazwa:"Rezerwa wolnego miejsca",typ:"liczba",wartosc:60,domyslna:60,min:20,max:300,jednostka:"GB",kiedy:"od_razu",opis:"Budowa nie zacznie się, gdy na dysku roboczym jest mniej wolnego miejsca. Chroni przed przerwaniem w połowie."},
  {id:"skrypty_ref",nazwa:"Źródło generatora",typ:"tekst",wartosc:"main",domyslna:"main",kiedy:"po_budowie",opis:"Gałąź albo znacznik, z którego agent bierze skrypty budowy. Faktycznie użyty commit widać na ekranie Źródła."}]},
 {nazwa:"Ciekawe miejsca",parametry:[{id:"prog_punktow",nazwa:"Minimalna atrakcyjność",typ:"liczba",wartosc:42,domyslna:40,min:0,max:100,jednostka:"pkt",kiedy:"po_budowie",opis:"Miejsca z niższą oceną nie trafiają do mapy. Ocena łączy popularność artykułu w Wikipedii, liczbę języków i typ obiektu."},
  {id:"limit_okolica",nazwa:"Zagęszczenie atrakcji",typ:"liczba",wartosc:1,domyslna:1,min:1,max:10,jednostka:"na obszar",kiedy:"po_budowie",opis:"Ile miejsc z jednej grupy może być na obszarze ok. 10 × 10 km. Większa wartość to gęstsza mapa."},
  {id:"alarm_zmiany",nazwa:"Próg alarmu zmiany",typ:"liczba",wartosc:20,domyslna:20,min:5,max:80,jednostka:"%",kiedy:"od_razu",opis:"Gdy liczba miejsc w grupie zmieni się o więcej, odświeżenie czeka na Twoją decyzję zamiast wejść do mapy."}]},
 {nazwa:"Miejsca i drzewa",parametry:[{id:"poi_max",nazwa:"Maksymalna liczba POI",typ:"liczba",wartosc:300000,domyslna:300000,min:50000,max:600000,jednostka:"szt.",kiedy:"po_budowie",opis:"Limit techniczny pliku miejsc. Po przekroczeniu odpadają miejsca o najniższym priorytecie; stacje paliw są chronione."},
  {id:"drzewa_las_mb",nazwa:"Budżet drzew punktowych",typ:"liczba",wartosc:280,domyslna:200,min:0,max:600,jednostka:"MB",kiedy:"po_budowie",opis:"Ile megabajtów paczki mogą zająć pojedyncze drzewa rozsypane w lasach. 0 wyłącza je całkiem."},
  {id:"drzewa_pas_m",nazwa:"Zasięg drzew od drogi",typ:"liczba",wartosc:60,domyslna:60,min:0,max:500,jednostka:"m",kiedy:"po_budowie",opis:"Drzewa punktowe tylko w pasie o tej szerokości od drogi. 0 oznacza brak ograniczenia."}]}],
 historia:[{n:"12",kiedy:"2026-12-10 21:14",id:"drzewa_las_mb",bylo:200,jest:280},{n:"11",kiedy:"2026-12-02 19:40",id:"prog_punktow",bylo:40,jest:42}]};
const stan={zalogowany:true,pin_ustawiony:true,biezaca:null,wersje:[],apk_aktywne:false,kontakt:{ts:"2026-12-13 19:42",ip:"192.168.1.64",wersja:"1.0.1"},klucz_app_ustawiony:true,tomtom_ustawiony:true,here_ustawiony:true,places_ustawiony:true,places_limit:200,ekipa_ustawiona:true,
 dodatek_url:"http://192.168.1.32:8098",dodatek_klucz_ustawiony:true,dodatek_url_zew:"https://dodatek.example.org",stacja_url_zew:"",mapy_url_zew:"https://stacja.przyklad.ts.net",agent_map_url:"",agent_map_url_domyslny:"http://192.168.1.31:8091/apex-mapy",mapa_url:"http://192.168.1.29:8988",
 kopie:[{plik:"kopia-20261213-1942.json",bajty:48211},{plik:"kopia-20261212-0810.json",bajty:47102}],dzienniki:[{plik:"log-20261213-1730.txt",kiedy:"2026-12-13 17:30",bajty:182044},{plik:"log-20261212-0915.txt",kiedy:"2026-12-12 09:15",bajty:90112}]};
const uslugi={ekipa:true,mapa:true,places_dzis:12,tomtom:true,here:true,korki:{app_kiedy:"2026-12-13T17:31:00",app:{"TOMTOM.INCIDENTS":412,"TOMTOM.ROUTING":1830,"HERE.INCIDENTS":95,"HERE.ROUTING":210},dodatek:{tomtom:118,here:40}}};
const uwagi=[{id:"u1",czas:1797183000,kto:"Paweł",wersja:"1.0.0",mapa:"2026-12-01",urzadzenie:"OPPO A79",tekst:"Na rondzie w Mikołowie strzałka pokazuje trzeci zjazd, a powinien być drugi.",obrazy:[]},{id:"u2",czas:1797096600,kto:"Adrian",wersja:"1.0.1",mapa:"2026-12-01",urzadzenie:"Navitel T797",tekst:"Brakuje stacji paliw przy DK81 za Skoczowem.",obrazy:[]},{id:"u3",czas:1796900000,kto:"Marek",wersja:"1.0.0",tekst:"Super działa pętla „mam 2 godziny”.",zalatwiona:"10.12",obrazy:[]}];
const koledzy={adres_map:"https://stacja.przyklad.ts.net",koledzy:[{id:"k1",imie:"Paweł",stan:"aktywny",trasy:"osobny",utworzony:"2026-11-30",ostatnio:"2026-12-13 08:12",pobran:3,bajtow:10936369767},{id:"k2",imie:"Marek",stan:"aktywny",trasy:"osobny",utworzony:"2026-12-02",ostatnio:"2026-12-11 20:40",pobran:1,bajtow:3645456589},{id:"k3",imie:"Test-Mac",stan:"odwołany",odwolany:true,utworzony:"2026-11-29",ostatnio:"2026-11-29 23:10",pobran:1,bajtow:1048576}]};
const planer={adres:"https://ekipa.example.org",ludzie:[{id:"p1",imie:"Adam",pin:true,admin:true,link:null,urzadzenia:[{nazwa:"Navitel T797",ostatnio:1797183000}],tras:3},{id:"p2",imie:"Marek",pin:false,admin:false,link:1797700000,urzadzenia:[],tras:0},{id:"p3",imie:"Tomek",pin:false,admin:false,link:null,urzadzenia:[],tras:0}]};
let wybor={},ustApp={"pokazujKorki":"tak","limitPredkosciOstrzezenie":"10"};
const APKK={biezaca:null,u_kolegow:{versionCode:510,versionName:"1.0.0",sha256:"cd".repeat(32)},mozna:false,powody:["na Stacji nie ma żadnej wersji aplikacji"],kontrole:[],zmiany:[],zrodla:"",stan:{status:"brak"}};
const mapy=()=>{const a=SC[scen],o={wybor,regiony:["polska"],warstwy:WARSTWY,stacja_mapa:{mapa:{region:"polska",built:"2026-12-01",bytes:3640395585,sha256:"8100d12a6f0b4c1e9d7a3b5c2e4f60718293a4b5c6d7e8f9012a3b4c5d6e32a6"},pobieranie:{},powiaty:{liczba:380,data:"2026-11-29",bytes:314368}},harmonogram,parametry,
  opublikowane:[{id:"polska",nazwa:"Polska",data:"2026-12-01",bytes:3640395585,sha256:"8100d12a6f0b4c1e9d7a3b5c2e4f60718293a4b5c6d7e8f9012a3b4c5d6e32a6"},{id:"powiaty",nazwa:"Powiaty",data:"2026-11-29",bytes:314368}]};
 if(a)o.agent=a;else o.agent_blad="agent map nie odpowiada";return o};
const J=(o,st)=>new Response(JSON.stringify(o),{status:st||200,headers:{"Content-Type":"application/json"}});
const prawdziwy=window.fetch.bind(window);
window.fetch=async(u,opt)=>{u=String(u);const body=opt&&opt.body&&typeof opt.body==="string"?JSON.parse(opt.body||"{}"):{};await new Promise(r=>setTimeout(r,120));
 if(window.DEMO_OFFLINE&&u.includes("/api/apex/stan"))throw new TypeError("offline");
 if(u==="/api/stan")return J({wersja_stacji:"1.6.0 (makieta)",aktualizacja:{sprawdzono:"19:40",przycisk:true}});
 if(u.includes("/api/apex/stan"))return J(stan);
 if(u.includes("/api/apex/login")||u.endsWith("/api/apex/pin"))return J({sesja:"demo"});
 if(u.includes("/api/apex/aplikacja-opublikuj"))return J({ok:true,odp:"Makieta: nic nie zostało opublikowane."});
 if(u.includes("/api/apex/aplikacja-kolegow"))return J(APKK);
 if(u.includes("/api/apex/mapy-profil")){wybor.polska={budynki:body.budynki,pola:body.pola};return J({ok:true,odp:"Profil zapisany (makieta)."})}
 if(u.includes("/api/apex/mapy-polecenie")){window.DEMO_POST=(window.DEMO_POST||[]).concat([body]);if(body.op==="zasoby_sprzataj"&&body.potwierdzam!==true)return J({ok:true,odp:"Do zwolnienia 12,3 GB (2 pliki OSM, 1 wydanie Overture)."});const all=parametry.grupy.flatMap(g=>g.parametry),p=all.find(x=>x.id===body.id);
  if(body.op==="parametr_ustaw"&&p){if(p.id==="okno_od"&&!/^\d\d:\d\d$/.test(body.wartosc))return J({blad:"godzina musi mieć postać GG:MM"},400);p.wartosc=p.typ==="przelacznik"?body.wartosc==="tak":p.typ==="liczba"?+body.wartosc:body.wartosc}
  if(body.op==="parametr_domyslny"&&p)p.wartosc=p.domyslna;return J({ok:true,odp:"(makieta)"})}
 if(u.includes("/api/apex/mapy-akcja")||u.includes("/api/apex/mapa-pobierz"))return J({ok:true,odp:"Makieta: nic nie zostało uruchomione."});
 if(u.includes("/api/apex/mapy"))return J(mapy());
 if(u.includes("/api/apex/mapa"))return J({ustawiona:true,ok:true,built:"2026-12-01",bytes:3640395585,sha256:"8100d12a6f0b4c1e9d7a3b5c2e4f60718293a4b5c6d7e8f9012a3b4c5d6e32a6"});
 if(u.includes("/api/apex/agent-status"))return J(SC[scen]?{ustawiony:true,ok:true,pola:[["Stan",SC[scen].status],["Wolne miejsce","212 GB"]]}:{ustawiony:true,ok:false,blad:"agent map nie odpowiada"});
 if(u.includes("/api/apex/uslugi"))return J(uslugi);
 if(u.includes("/api/apex/diagnostyka")){const T=new Date().toISOString().slice(0,19).replace("T"," "),U=(id,nazwa,status,komunikat,zrodlo,dostepna)=>({id,nazwa,status,komunikat,zrodlo,dostepna:dostepna===undefined?true:dostepna,sprawdzono:T,wiek_s:0,blad:status==="ERROR"?komunikat:null});
  const ag=SC[scen];const uslugi=[U("stacja","Stacja (ten serwer)","OK","wersja 1.7.1, wolne 11,2 GB","dysk i pliki danych Stacji"),U("aktualizator","Aktualizator Stacji","OK","ostatnie sprawdzenie 2026-12-24 20:05","znaczniki aktualizatora (systemd)"),
   U("tablet","Tablet z aplikacją Apex","UNKNOWN","ostatni kontakt 2026-12-23 17:12 (27 h temu; 192.168.1.57, Apex 1.0.11). Tablet bywa wyłączony albo poza domem, więc brak kontaktu nie jest błędem","ostatnie żądanie aplikacji (kontakt.json)",null),
   ag?U("agent_map","Agent map (Mac)",ag.status==="blad"?"DEGRADED":"OK",ag.status==="blad"?"agent odpowiada; ostatnia operacja zakończyła się błędem":"odpowiada, stan: "+ag.status,"status.json agenta map"):U("agent_map","Agent map (Mac)","ERROR","agent map nie odpowiada","status.json agenta map",false),
   U("katalog","Katalog pobierania (GitHub)","OK","map w katalogu: 1, Polska z 2026-12-01","katalog.json (apex-pobieranie)"),U("mapa_stacja","Mapa na Stacji","OK","Polska 2026-12-01, zgodna z katalogiem","plik map.zip na Stacji i katalog"),
   U("mapy_koledzy","Serwer map i kodów dla kolegów","OK","port 8992 przyjmuje połączenia; mapy idą z GitHuba, tędy tylko kody","połączenie z portem serwera map"),U("koledzy","Klucze kolegów","OK","aktywnych kolegów: 2","koledzy.json"),
   U("ekipa","Serwis Ekipy","OK","odpowiada i przyjmuje klucz administratora (uwag: 3)","zapytanie do serwisu Ekipy"),U("dodatek","Dodatek tras w Home Assistant","DEGRADED","dodatek odpowiada, ale odrzuca klucz ekranu","zapytanie do dodatku (apex-para)"),
   U("silnik_map","Silnik map (paczka w domu)","DISABLED","adres silnika map nie jest ustawiony","manifest paczki w silniku map",null),U("korki_tomtom","Korki TomTom","UNKNOWN","klucz jest ustawiony; jego poprawności Stacja nie sprawdza (każde zapytanie zużywa limit dostawcy)","ustawienia Stacji",null),
   U("korki_here","Korki HERE","DISABLED","brak klucza: korki HERE wyłączone","ustawienia Stacji",null),U("paliwo_google","Ceny paliw (Google Places)","UNKNOWN","klucz jest ustawiony, dziś 13 z 200 zapytań; poprawności klucza Stacja nie sprawdza bez zapytania","ustawienia Stacji i dobowy licznik zapytań",null)];
  const pod={};for(const k of ["OK","DEGRADED","ERROR","UNKNOWN","DISABLED"])pod[k]=uslugi.filter(x=>x.status===k).length;return J({sprawdzono:T,uslugi,podsumowanie:pod,z_pamieci:false,wiek_s:0})}
 if(u.includes("/api/apex/wyloguj")||u.includes("/api/aktualizuj"))return J({ok:true});
 if(u.includes("/api/apex/ustawienia-app")){if(opt&&opt.method==="POST")ustApp=body.ustawienia;return J({ustawienia:ustApp})}
 if(u.includes("/api/apex/sekrety"))return J({kluczApp:"PRZYKLAD-KLUCZ-0000",tomtomKey:"PRZYKLAD-TOMTOM",hereKey:"PRZYKLAD-HERE",googlePlacesKey:"PRZYKLAD-GOOGLE",ekipaAdmin:"PRZYKLAD-EKIPA",dodatekKlucz:"PRZYKLAD-EKRAN"});
 if(u.includes("/api/apex/uwaga-status")){const x=uwagi.find(y=>y.id===body.id);if(x)x.zalatwiona=body.zalatwiona?"dziś":"";return J({ok:true})}
 if(u.includes("/api/apex/uwagi"))return J({uwagi});
 if(u.includes("/api/apex/planer-dodaj")){planer.ludzie.push({id:"p"+Date.now(),imie:body.imie,pin:false,admin:!!body.admin,link:1799300000,urzadzenia:[],tras:0});return J({id:"p",link:"https://ekipa.example.org/planer#zapros=ABCDEFGH2345",do:1799300000})}
 if(u.includes("/api/apex/planer-link")){const x=planer.ludzie.find(y=>y.id===body.id);if(x)x.link=1799300000;return J({id:body.id,link:"https://ekipa.example.org/planer#zapros=ABCDEFGH2345",do:1799300000})}
 if(u.includes("/api/apex/planer-cofnij")){const x=planer.ludzie.find(y=>y.id===body.id);if(x)x.link=null;return J({})}
 if(u.includes("/api/apex/planer-usun")){planer.ludzie=planer.ludzie.filter(y=>y.id!==body.id);return J({})}
 if(u.includes("/api/apex/planer"))return J(planer);
 if(u.includes("/api/apex/koledzy-dodaj")){koledzy.koledzy.unshift({id:"k"+Date.now(),imie:body.imie||"?",stan:"czeka na kod",utworzony:"dziś",pobran:0,bajtow:0});return J({kod:"4827-1693"})}
 if(u.includes("/api/apex/koledzy-odwolaj")){const x=koledzy.koledzy.find(y=>y.id===body.id);if(x){x.odwolany=true;x.stan="odwołany"}return J({ok:true})}
 if(u.includes("/api/apex/koledzy"))return J(koledzy);
 if(u.includes("/api/apex/paliwo-test"))return J({stacje:[{nazwa:"Stacja A",ceny:[]},{nazwa:"Stacja B",ceny:[]}],zapytan_dzis:13,limit:200});
 if(u.includes("/api/apex/dziennik/"))return new Response("19:41:02 I Apex start 1.0.1\n19:41:03 I mapa polska 2026-12-01\n(makieta)");
 if(u.includes("/api/"))return J({ok:true});
 return prawdziwy(u,opt)};
// pasek makiety: wybór scenariusza
window.addEventListener("DOMContentLoaded",()=>{const b=document.createElement("div");b.style.cssText="position:fixed;right:8px;bottom:"+(innerWidth<720?80:8)+"px;z-index:20;background:#7a1fa2;color:#fff;border-radius:10px;padding:6px 10px;font:600 12px system-ui;display:flex;gap:6px;align-items:center;box-shadow:0 2px 8px #0006";
 b.innerHTML='MAKIETA <select aria-label="Scenariusz" style="min-height:30px;font:inherit;color:#111;background:#fff;border-radius:6px;padding:0 6px"><option value="buduje">budowa trwa</option><option value="gotowa">gotowa, bez wyników kontroli</option><option value="gotowa_ok">gotowa, bramka dopuszcza publikację</option><option value="gotowa_dane">gotowa, z wynikami kontroli</option><option value="blad">błąd budowy</option><option value="bezczynny">bezczynny, ciekawe do decyzji</option><option value="mg_buduje">mapgen: etap 5 z 12</option><option value="mg_blad">mapgen: błąd graf_ir</option><option value="mg_zatrzymana">mapgen: zatrzymana</option><option value="mg_czeka_podpis">mapgen: czeka na podpis</option><option value="mg_haslo">mapgen: czeka na hasło</option><option value="mg_podpisano">mapgen: podpisano</option><option value="mg_podpis_blad">mapgen: podpis nieudany</option><option value="mg_tablet">mapgen: tylko tablet, nie wysłano</option><option value="mg_tablet_trwa">mapgen: wysyłka na tablet trwa</option><option value="mg_tablet_wyslano">mapgen: wysłano na tablet</option><option value="mg_tablet_blad">mapgen: wysyłka nieudana</option><option value="brak_agenta">agent nie odpowiada</option></select>';
 const s=b.querySelector("select");s.value=scen;s.onchange=()=>{try{sessionStorage.setItem("demoScen",s.value)}catch(e){}location.reload()};document.body.appendChild(b)});
})();
