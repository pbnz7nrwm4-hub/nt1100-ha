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
 buduje:{ma:["Zbuduj Polskę teraz"],nie:["Zbuduj mapę od zera","Podpisz paczkę"]},
};
(async()=>{const br=await chromium.launch();let zle=0;
 for(const [sc,o] of Object.entries(SC)){for(const w of [[1200,900],[390,800]]){
  const ctx=await br.newContext({viewport:{width:w[0],height:w[1]}}),pg=await ctx.newPage(),bl=[];
  pg.on("console",m=>{if(m.type()==="error")bl.push("console: "+m.text())});pg.on("pageerror",e=>bl.push("pageerror: "+e.message));
  await pg.addInitScript(s=>{try{sessionStorage.setItem("demoScen",s)}catch(e){}},sc);
  await pg.goto("file://"+plik+"#budowa");await pg.waitForSelector("#bmbud",{timeout:8000}).catch(()=>bl.push("brak #bmbud"));
  const t=await pg.evaluate(()=>document.body.innerText),html=await pg.evaluate(()=>document.getElementById("app").innerHTML);
  for(const x of o.ma)if(!t.includes(x))bl.push("brak tekstu: "+x);
  for(const x of o.nie)if(t.includes(x))bl.push("nie powinno być: "+x);
  if(o.litery&&html.includes(o.litery))bl.push("niezescapowany tekst agenta");
  if(sc.startsWith("mg_")){const ax=await pg.$$eval(".axis div",e=>e.length);if(ax!==12)bl.push("oś: "+ax+" zamiast 12");
   const sz=await pg.evaluate(()=>document.documentElement.scrollWidth-document.documentElement.clientWidth);if(sz>1)bl.push("poziomy przesuw "+sz+"px")}
  console.log((bl.length?"ZLE ":"ok  ")+sc+" "+w[0]+(bl.length?" "+bl.join(" | "):""));zle+=bl.length;await ctx.close()}}
 // log: stan otwarcia i przewinięcie przeżywają ponowne rysowanie
 {const ctx=await br.newContext({viewport:{width:1200,height:900}}),pg=await ctx.newPage();await pg.addInitScript(()=>{try{sessionStorage.setItem("demoScen","mg_buduje")}catch(e){}});
  await pg.goto("file://"+plik+"#budowa");await pg.waitForSelector("#bmlog");await pg.click("#bmlog summary");
  await pg.evaluate(()=>{BMLOG.dolu=true});await pg.evaluate(()=>ladujBudowe());await pg.waitForTimeout(400);
  const o=await pg.evaluate(()=>{const d=document.getElementById("bmlog"),p=document.getElementById("bmlogpre");return [d.open,p.scrollHeight-p.scrollTop-p.clientHeight<24]});
  if(!o[0]){console.log("ZLE dziennik zamknął się po odświeżeniu");zle++}else console.log("ok  dziennik zostaje otwarty po odświeżeniu");await ctx.close()}
 await br.close();process.exit(zle?1:0)})();
