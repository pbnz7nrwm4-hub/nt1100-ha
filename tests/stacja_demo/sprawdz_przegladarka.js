// Sprawdza makietę w Chromium (Playwright): dla każdego scenariusza mapgen ładuje ekran Budowa, nie może być błędów w konsoli,
// a kluczowe teksty muszą być widoczne. Użycie: node tests/stacja_demo/sprawdz_przegladarka.js <makieta.html>
const {chromium}=require('playwright');
const plik=process.argv[2];
const SC={
 mg_buduje:{ma:["Zbuduj mapę od zera","Zatrzymaj","Kontrola wstępna","Pobranie OSM (Geofabrik)","bez zmian, pominięty","2,1 GB, 2026-12-16","Dziennik (ostatnie wiersze)","20261217-210000","8d12f1a"],nie:["Wznów","Podpisz paczkę"],pill:"buduje"},
 mg_blad:{ma:["Błąd w etapie: Graf: IR i bramka","12 blokad","BLOKADA R4.1","Wznów","Zbuduj mapę od zera"],nie:["Zatrzymaj","Podpisz paczkę"],pill:"błąd",litery:"<script>alert(1)</script>"},
 mg_zatrzymana:{ma:["zatrzymana","Wznów","Zbuduj mapę od zera"],nie:["Zatrzymaj","Podpisz paczkę"]},
 mg_czeka_podpis:{ma:["czeka na podpis","Podpisz paczkę"],nie:["Zatrzymaj","Wznów","Suma plików"]},
 mg_haslo:{ma:["Na Macu czeka okienko z hasłem","Podpisz paczkę"],nie:["Paczka podpisana"]},
 mg_podpisano:{ma:["Paczka podpisana.","3fa91c0b","gg-20261217-8d12f1","Suma plików (SHA-256)"],nie:["Podpisz paczkę","Zatrzymaj"]},
 mg_podpis_blad:{ma:["Podpisanie nie powiodło się.","zły klucz albo hasło","Podpisz paczkę"],nie:["Paczka podpisana"]},
 buduje:{ma:["Zbuduj Polskę teraz"],nie:["Zbuduj mapę od zera","Podpisz paczkę","Wyślij na tablet","Posprzątaj zasoby"]},
 // etap 2 (KONTRAKT.md §9.2–9.3)
 mg_tablet:{ma:["podpisana, tylko na tablet","Wyślij na tablet","Tej paczki jeszcze nie wysłano na tablet","Budowy","20261218-093153","Usuń","bieżąca","Dysk","do zwolnienia 12,3 GB","Posprzątaj zasoby","OSM 2026-12-16 · Overture 2026-12-16.0","61,2 GB","brak danych"],nie:["gotowa do publikacji","Podpisz paczkę","Wysyłka na tablet:"],pill:"podpisana, tylko na tablet",usun:2},
 mg_tablet_trwa:{ma:["Wysyłka na tablet: 42%","kopiuję na tablet: 2,4 GB z 5,6 GB","Wysyłam na tablet…"],nie:["Paczka jest na tablecie."]},
 mg_tablet_wyslano:{ma:["Paczka jest na tablecie.","/sdcard/Download/APEX-MAP-POLAND-GRAPH2-RC-20261217-210000.zip","Wyślij na tablet"],nie:["nie powiodła się"]},
 mg_tablet_blad:{ma:["Wysyłka na tablet nie powiodła się.","potwierdź na ekranie tabletu <b>x</b>","Wyślij na tablet"],nie:["Paczka jest na tablecie."],litery:"<img src=x",usun:2},
 mg_podpisano_pub:{sc:"mg_podpisano",ma:["gotowa do publikacji"],nie:[],pill:"gotowa do publikacji"},
};
(async()=>{const br=await chromium.launch();let zle=0;
 for(const [nazwa,o] of Object.entries(SC)){const sc=o.sc||nazwa;for(const w of [[1200,900],[390,800]]){
  const ctx=await br.newContext({viewport:{width:w[0],height:w[1]}}),pg=await ctx.newPage(),bl=[];
  pg.on("console",m=>{if(m.type()==="error")bl.push("console: "+m.text())});pg.on("pageerror",e=>bl.push("pageerror: "+e.message));
  await pg.addInitScript(s=>{try{sessionStorage.setItem("demoScen",s)}catch(e){}},sc);
  await pg.goto("file://"+plik+"#budowa");await pg.waitForSelector("#bmbud",{timeout:8000}).catch(()=>bl.push("brak #bmbud"));
  const t=await pg.evaluate(()=>document.body.innerText),html=await pg.evaluate(()=>document.getElementById("app").innerHTML);
  for(const x of o.ma)if(!t.includes(x))bl.push("brak tekstu: "+x);
  for(const x of o.nie)if(t.includes(x))bl.push("nie powinno być: "+x);
  if(o.litery&&html.includes(o.litery))bl.push("niezescapowany tekst agenta");
  if(o.pill){const p=await pg.$eval(".top .pill",e=>e.innerText).catch(()=>"");if(!p.includes(o.pill))bl.push("pigułka: "+p)}
  if(o.usun!==undefined){const n=await pg.$$eval("[data-bmusun]",e=>e.length);if(n!==o.usun)bl.push("przyciski Usuń: "+n+" zamiast "+o.usun)}
  if(sc.startsWith("mg_")){const ax=await pg.$$eval(".axis div",e=>e.length);if(ax!==12)bl.push("oś: "+ax+" zamiast 12");
   const sz=await pg.evaluate(()=>document.documentElement.scrollWidth-document.documentElement.clientWidth);if(sz>1)bl.push("poziomy przesuw "+sz+"px")}
  console.log((bl.length?"ZLE ":"ok  ")+nazwa+" "+w[0]+(bl.length?" "+bl.join(" | "):""));zle+=bl.length;await ctx.close()}}
 // log: stan otwarcia i przewinięcie przeżywają ponowne rysowanie
 {const ctx=await br.newContext({viewport:{width:1200,height:900}}),pg=await ctx.newPage();await pg.addInitScript(()=>{try{sessionStorage.setItem("demoScen","mg_buduje")}catch(e){}});
  await pg.goto("file://"+plik+"#budowa");await pg.waitForSelector("#bmlog");await pg.click("#bmlog summary");
  await pg.evaluate(()=>{BMLOG.dolu=true});await pg.evaluate(()=>ladujBudowe());await pg.waitForTimeout(400);
  const o=await pg.evaluate(()=>{const d=document.getElementById("bmlog"),p=document.getElementById("bmlogpre");return [d.open,p.scrollHeight-p.scrollTop-p.clientHeight<24]});
  if(!o[0]){console.log("ZLE dziennik zamknął się po odświeżeniu");zle++}else console.log("ok  dziennik zostaje otwarty po odświeżeniu");await ctx.close()}
 // etap 2: przyciski wysyłają właściwe polecenia; sprzątanie dopiero po drugim kroku; usunięcie z ID i potwierdzeniem
 {const ctx=await br.newContext({viewport:{width:390,height:800}}),pg=await ctx.newPage(),bl=[],dialogi=[];await pg.addInitScript(()=>{try{sessionStorage.setItem("demoScen","mg_tablet")}catch(e){}});
  pg.on("dialog",d=>{dialogi.push(d.message());d.accept()});pg.on("pageerror",e=>bl.push("pageerror: "+e.message));
  await pg.goto("file://"+plik+"#budowa");await pg.waitForSelector("#bmsprzataj");
  const posty=()=>pg.evaluate(()=>(window.DEMO_POST||[]).map(b=>JSON.stringify(b)));
  await pg.click("#bmsprzataj");await pg.waitForSelector("#bmsprztak",{timeout:5000}).catch(()=>bl.push("brak drugiego kroku sprzątania"));
  let t=await pg.evaluate(()=>document.body.innerText);if(!t.includes("Do zwolnienia 12,3 GB"))bl.push("brak wyniku na sucho");
  let p=await posty();if(p.join()!=='{"op":"zasoby_sprzataj"}')bl.push("pierwszy krok: "+p.join());
  await pg.click("#bmsprznie");await pg.waitForSelector("#bmsprzataj");if((await posty()).length!==1)bl.push("Anuluj coś wysłał");
  await pg.click("#bmsprzataj");await pg.waitForSelector("#bmsprztak");await pg.click("#bmsprztak");await pg.waitForTimeout(400);
  p=await posty();if(p[p.length-1]!=='{"op":"zasoby_sprzataj","potwierdzam":true}')bl.push("drugi krok: "+p[p.length-1]);
  await pg.waitForSelector("[data-bmusun]");await pg.click('[data-bmusun="20261218-093153"]');await pg.waitForTimeout(400);
  p=await posty();if(p[p.length-1]!=='{"op":"budowa_usun","id":"20261218-093153","potwierdzam":true}')bl.push("usuń: "+p[p.length-1]);
  if(!dialogi.some(d=>d.includes("20261218-093153")))bl.push("potwierdzenie usunięcia bez ID");
  await pg.waitForSelector("#bmtablet");await pg.click("#bmtablet");await pg.waitForTimeout(400);
  p=await posty();if(p[p.length-1]!=='{"op":"tablet_wyslij"}')bl.push("tablet: "+p[p.length-1]);
  if(dialogi.length!==2)bl.push("potwierdzeń: "+dialogi.length+" zamiast 2 (usuń, tablet)");
  console.log((bl.length?"ZLE ":"ok  ")+"etap 2: polecenia i potwierdzenia"+(bl.length?" "+bl.join(" | "):""));zle+=bl.length;await ctx.close()}
 await br.close();process.exit(zle?1:0)})();
