// Stacja 1.8: karta „Aplikacja dla kolegów” w Chromium na PRAWDZIWYM serwerze Stacji z atrapą Maca.
// Uruchamia tests/test_stacja_aplikacja.py; ZRZUTY=<katalog> zapisuje obrazy.
const {chromium}=require('playwright');
const [BAZA,STER,SUMA]=process.argv.slice(2),PIN="482913";
const ster=async co=>{const r=await fetch(STER,{method:"POST",body:JSON.stringify(co)});if(!r.ok)throw new Error("sterowanie "+r.status)};
const zlecenia=async()=>(await (await fetch(STER)).json()).zlecenia;
const STARA={versionCode:510,versionName:"1.0.0",sha256:"cd".repeat(32)},NOWA={versionCode:542,versionName:"1.0.32",sha256:SUMA};
let zle=0;const wynik=(n,bl)=>{console.log((bl.length?"ZLE ":"ok  ")+n+(bl.length?" "+bl.join(" | "):""));zle+=bl.length};
(async()=>{const br=await chromium.launch();
 for(const [sz,wys,motyw] of [[390,800,"jasny"],[390,800,"ciemny"],[1200,900,"jasny"]]){
  const S=" "+sz+" "+motyw,ctx=await br.newContext({viewport:{width:sz,height:wys},deviceScaleFactor:2,colorScheme:motyw==="ciemny"?"dark":"light"}),pg=await ctx.newPage(),kons=[];
  pg.on("console",m=>{if(m.type()==="error"&&!/status of [45]\d\d/.test(m.text()))kons.push(m.text())});pg.on("pageerror",e=>kons.push("pageerror "+e.message));
  const karta=()=>pg.$eval("#akkarta",e=>e.innerText).catch(()=>"");
  const ma=async(lista,nie)=>{const t=await karta(),bl=[];for(const x of lista)if(!t.includes(x))bl.push("brak „"+x+"” w: "+t.slice(0,200).replace(/\n/g," / "));for(const x of nie||[])if(t.includes(x))bl.push("niepotrzebne „"+x+"”");
   const w=await pg.evaluate(()=>document.documentElement.scrollWidth-document.documentElement.clientWidth);if(w>1)bl.push("poziomy przesuw "+w);return bl};
  const zrzut=async n=>{if(process.env.ZRZUTY){const e=await pg.$("#akkarta");await e.screenshot({path:process.env.ZRZUTY+"/"+n+"-"+sz+"-"+motyw+".png"})}};
  const swieza=async co=>{await ster(co);await pg.evaluate(()=>{AK=null;AKP=false;render()});await pg.waitForFunction(()=>AK,null,{timeout:15000});await pg.waitForTimeout(150)};
  await ster({zeruj:true,odp:"zgoda",stan:{status:"brak"},u:STARA});
  await pg.goto(BAZA+"/apex");await pg.waitForSelector("#pin");await pg.fill("#pin",PIN);await pg.click("#blog");await pg.waitForSelector("#diagods",{timeout:15000});
  await pg.evaluate(m=>motyw(m),motyw);
  await pg.evaluate(()=>idz("tablet"));await pg.waitForSelector("#akpub",{timeout:15000}).catch(()=>{});

  let bl=await ma(["Aplikacja dla kolegów","1.0.0","1.0.32","Opublikuj 1.0.32 kolegom"],["Tak, wydaj"]);await zrzut("1-karta");wynik("karta z przyciskiem"+S,bl);

  await pg.click("#akpub");bl=await ma(["Wydać Apex 1.0.32 wszystkim kolegom?","Panel interkomu","<b>wolno</b>","kod źródłowy","nie da się cofnąć"]);
  if(await zlecenia())bl.push("zlecenie poszło bez potwierdzenia");
  await zrzut("2-potwierdzenie");await pg.click("#aknie");bl=bl.concat(await ma(["Opublikuj 1.0.32 kolegom"],["Tak, wydaj"]));wynik("potwierdzenie i anulowanie"+S,bl);

  bl=[];await pg.click("#akpub");await ster({stan:{status:"publikuje",krok:"wysyłanie na GitHub",versionCode:542,versionName:"1.0.32"}});
  await pg.evaluate(()=>{const b=document.getElementById("aktak");b.click();b.click();b.click()});await pg.waitForTimeout(3800);
  if(await zlecenia()!==1)bl.push("zleceń "+await zlecenia()+" zamiast 1");
  bl=bl.concat(await ma(["Publikuję 1.0.32: wysyłanie na GitHub"],["Tak, wydaj","Opublikuj 1.0.32"]));await zrzut("3-trwa");
  await ster({stan:{status:"opublikowana",versionCode:542,versionName:"1.0.32"},u:NOWA});await pg.waitForTimeout(5800);          // strona sama odświeża stan
  bl=bl.concat(await ma(["koledzy mają bieżącą"],["Opublikuj 1.0.32"]));await zrzut("4-gotowe");wynik("jedno zlecenie i stan do końca"+S,bl);

  await swieza({u:STARA,odp:"odmowa",stan:{status:"blad",blad:"brak internetu",versionCode:542}});
  bl=await ma(["Ostatnia próba się nie udała: brak internetu","Nie można teraz wydać 1.0.32","Kontrola po budowie","Sprawdź ponownie"],["Opublikuj 1.0.32"]);await zrzut("5-odmowa");wynik("odmowa z powodem"+S,bl);

  await swieza({odp:"stary",stan:{status:"brak"}});bl=await ma(["aktualizacja panelu na Macu"],["Opublikuj 1.0.32"]);wynik("stary panel na Macu"+S,bl.concat(kons));
  await ctx.close()}
 await br.close();process.exit(zle?1:0)})().catch(e=>{console.log("ZLE wyjątek "+e.message);process.exit(1)});
