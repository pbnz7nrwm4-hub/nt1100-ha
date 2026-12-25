// Stacja 1.7: przepływ operatora w Chromium na PRAWDZIWYM serwerze Stacji (katalog tymczasowy) z atrapą agenta map.
// Uruchamia tests/test_stacja_17_przegladarka.py; użycie ręczne: node operator17.js <adres Stacji> <adres sterowania atrapą>
const {chromium}=require('playwright');
const [BAZA,STER]=process.argv.slice(2);
const PIN="482913",NOWY="975310";
const ster=async(co)=>{const r=await fetch(STER,{method:"POST",body:JSON.stringify(co)});if(!r.ok)throw new Error("sterowanie "+r.status)};
let zle=0;
const DBG=process.env.DBG;const wynik=(nazwa,bl)=>{console.log((bl.length?"ZLE ":"ok  ")+nazwa+(bl.length?" "+bl.join(" | "):""));zle+=bl.length};
(async()=>{const br=await chromium.launch();
 for(const w of [[1200,900],[390,800]]){
  const S=" "+w[0],ctx=await br.newContext({viewport:{width:w[0],height:w[1]}}),pg=await ctx.newPage(),kons=[];
  pg.on("console",m=>{if(m.type()==="error"&&!/status of 4\d\d|status of 50\d/.test(m.text()))kons.push("console: "+m.text())});pg.on("pageerror",e=>kons.push("pageerror: "+e.message));
  pg.on("dialog",d=>d.accept());
  const tekst=()=>pg.evaluate(()=>document.body.innerText);
  const przesuw=async()=>{const sz=await pg.evaluate(()=>document.documentElement.scrollWidth-document.documentElement.clientWidth);return sz>1?["poziomy przesuw "+sz+"px"]:[]};
  const idz=async t=>{await pg.evaluate(t=>idz(t),t);await pg.waitForTimeout(700)};
  const ma=async(lista,nie)=>{const t=await tekst(),bl=[];if(DBG)console.log("   msg: "+JSON.stringify(await pg.$$eval(".msg",e=>e.map(x=>(x.hidden?"[h]":"")+x.className+":"+x.innerText.slice(0,160)))));for(const x of lista)if(!t.includes(x))bl.push("brak tekstu: "+x);for(const x of nie||[])if(t.includes(x))bl.push("nie powinno być: "+x);return bl};
  await ster({reset:true,pierwszy:w[0]===1200});

  // 1. logowanie (na pierwszej szerokości: pierwsze uruchomienie i ustawienie PIN-u)
  await pg.goto(BAZA+"/apex");await pg.waitForSelector("#pin");
  let bl=[];
  if(w[0]!==1200){await pg.fill("#pin","000000");await pg.click("#blog");await pg.waitForTimeout(500);bl=bl.concat(await ma(["Zły PIN."]));await ster({odblokuj:true})}
  await pg.fill("#pin",PIN);await pg.click("#blog");await pg.waitForSelector("#diagods",{timeout:15000}).catch(()=>bl.push("brak karty Stan usług"));
  await pg.waitForFunction(()=>DIAG&&DIAG.uslugi,null,{timeout:15000}).catch(()=>bl.push("diagnostyka nie doszła"));await pg.waitForTimeout(300);
  bl=bl.concat(await ma(["Stan usług","Agent map","Serwis Ekipy","Sprawdź teraz","Wymaga uwagi"]),await przesuw());
  wynik("logowanie i ekran Stan"+S,bl);
  if(process.env.ZRZUTY)await pg.screenshot({path:process.env.ZRZUTY+"/stan-"+w[0]+".png",fullPage:true});

  // 2. agent nie odpowiada: widać błąd, nie „działa”
  await ster({agent:"martwy"});await pg.click("#diagods");await pg.waitForFunction(()=>!DIAGBUSY,null,{timeout:20000});await pg.waitForTimeout(300);
  const wiersz=await pg.evaluate(()=>{const u=DIAG.uslugi.find(x=>x.id==="agent_map");return u.status+"|"+u.dostepna});
  bl=wiersz==="ERROR|true"?[]:["agent_map: "+wiersz];      // odpowiada, ale błędem HTTP 500: usługa osiągalna, stan BŁĄD
  await idz("budowa");await pg.evaluate(()=>ladujBudowe());await pg.waitForTimeout(800);if(DBG)console.log("   bud: "+JSON.stringify(await pg.evaluate(()=>[TAB,BM&&BM.agent_blad,BM&&!!BM.agent,wiekMap()])));bl=bl.concat(await ma(["HTTP 500"]),await przesuw());
  wynik("agent niedostępny pokazany jako błąd"+S,bl);

  // 3. publikacja: bramka bez zgody = przycisk zablokowany z powodem; ze zgodą: potwierdzenie i jasny wynik
  await ster({agent:"stary"});await idz("wydania");await pg.evaluate(()=>ladujBudowe());await pg.waitForTimeout(800);
  bl=await ma(["bramka_publikacji"]);
  if(!(await pg.$eval("#bmpub",b=>b.disabled).catch(()=>null)))bl.push("przycisk publikacji nie jest zablokowany dla agenta bez bramki");
  await ster({agent:"odmowa"});await pg.evaluate(()=>ladujBudowe());await pg.waitForTimeout(800);
  bl=bl.concat(await ma(["brak podpisu"]));
  if(!(await pg.$eval("#bmpub",b=>b.disabled).catch(()=>null)))bl.push("przycisk publikacji nie jest zablokowany przy odmowie bramki");
  bl=bl.concat(await przesuw());
  wynik("publikacja zablokowana z powodem"+S,bl);
  if(process.env.ZRZUTY)await pg.screenshot({path:process.env.ZRZUTY+"/wydania-zablokowane-"+w[0]+".png",fullPage:true});

  await ster({agent:"gotowa",post:"odmowa"});await pg.evaluate(()=>ladujBudowe());await pg.waitForTimeout(800);
  bl=[];if(await pg.$eval("#bmpub",b=>b.disabled).catch(()=>true))bl.push("przycisk publikacji zablokowany mimo zgody bramki");
  else{await pg.click("#bmpub");await pg.waitForSelector("#bmpubtak");await pg.click("#bmpubtak");await pg.waitForFunction(()=>!WTOKU,null,{timeout:15000});await pg.waitForTimeout(600);
   bl=bl.concat(await ma(["Agent map odmówił"],["Agent przyjął zlecenie publikacji"]));
   if(!(await pg.$(".msg.bad")))bl.push("błąd nie jest oznaczony jako błąd")}
  wynik("nieudana publikacja pokazana jako błąd"+S,bl);

  // 4. podwójne kliknięcie: jedno zlecenie
  await ster({agent:"gotowa",post:"wolno",licz:0});await pg.evaluate(()=>ladujBudowe());await pg.waitForTimeout(800);
  bl=[];await pg.click("#bmpub");await pg.waitForSelector("#bmpubtak");
  await pg.evaluate(()=>{const b=document.getElementById("bmpubtak");b.click();b.click();b.click()});
  await pg.waitForTimeout(300);
  if(await pg.$eval("#wtoku",e=>e.hidden).catch(()=>true))bl.push("brak informacji „Wykonuję…”");
  await pg.waitForTimeout(2500);
  const n=await (await fetch(STER)).json();if(n.posty!==1)bl.push("do agenta poszło "+n.posty+" zleceń zamiast 1");
  bl=bl.concat(await ma(["To jeszcze nie jest potwierdzenie publikacji"]));
  wynik("podwójne kliknięcie = jedno zlecenie"+S,bl);

  // 5. kolega: dodanie pokazuje kod, błąd walidacji jest czytelny
  await idz("koledzy");await pg.waitForSelector("#kolimie");bl=[];
  await pg.fill("#kolimie","<b>");await pg.click("#kolgen");await pg.waitForTimeout(600);if(!(await pg.$(".msg.bad")))bl.push("zła nazwa kolegi bez komunikatu błędu");
  await pg.fill("#kolimie","Marek"+w[0]);await pg.click("#kolgen");await pg.waitForTimeout(900);bl=bl.concat(await ma(["Marek"+w[0]]),await przesuw());
  wynik("dodanie kolegi"+S,bl);

  // 6. zmiana PIN-u wymaga dotychczasowego
  await idz("system");await pg.waitForSelector("#spin");bl=await przesuw();
  await pg.fill("#spin","111111");await pg.fill("#npin",NOWY);await pg.click("#zp");await pg.waitForTimeout(700);
  bl=bl.concat(await ma(["Dotychczasowy PIN się nie zgadza"]));if(!(await pg.$(".msg.bad")))bl.push("zły stary PIN bez komunikatu błędu");
  await pg.fill("#spin",PIN);await pg.fill("#npin",NOWY);await pg.click("#zp");await pg.waitForTimeout(900);
  if(await pg.$(".msg.bad"))bl.push("zmiana PIN-u dobrym starym PIN-em nie przeszła");
  await pg.fill("#spin",NOWY);await pg.fill("#npin",PIN);await pg.click("#zp");await pg.waitForTimeout(900);      // z powrotem, dla drugiej szerokości
  wynik("zmiana PIN-u"+S,bl);

  // 7. sesja wygasa: strona wraca do PIN-u z wyjaśnieniem, bez surowego błędu
  await ster({wygas:true});await idz("koledzy");await pg.waitForSelector("#pin",{timeout:8000}).catch(()=>{});
  bl=await ma(["Sesja wygasła"]);if(!(await pg.$("#pin")))bl.push("brak ekranu PIN po wygaśnięciu sesji");
  await pg.fill("#pin",PIN).catch(()=>{});await pg.click("#blog").catch(()=>{});await pg.waitForSelector("#kolimie",{timeout:8000}).catch(()=>bl.push("ponowne logowanie nie działa"));if(DBG)console.log("   po: "+(await tekst()).slice(0,300).replace(/\n/g," / "));
  wynik("wygaśnięcie sesji"+S,bl);

  // 8. wylogowanie unieważnia sesję na serwerze
  const tok=await pg.evaluate(()=>sessionStorage.getItem("apexSesja")||Object.values(sessionStorage).find(v=>v&&v.length>=32));
  await idz("system");await pg.waitForSelector("#wyl");await pg.click("#wyl");await pg.waitForSelector("#pin",{timeout:8000}).catch(()=>{});
  const r=await fetch(BAZA+"/api/apex/koledzy",{headers:{"X-Sesja":tok||"brak"}});
  bl=r.status===401?[]:["po wylogowaniu stary token daje HTTP "+r.status];if(!tok)bl.push("nie znaleziono tokenu sesji w przeglądarce");
  wynik("wylogowanie"+S,bl);
  wynik("konsola bez błędów"+S,kons);
  await ctx.close()}
 await br.close();process.exit(zle?1:0)})().catch(e=>{console.log("ZLE wyjątek skryptu: "+e.message);process.exit(2)});
