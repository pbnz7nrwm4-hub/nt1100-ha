#!/usr/bin/env python3
"""Poprawki stylu mapy Apex 1.0.5 (zgłoszenia z jazdy 16.12): tarcze numerów dróg, ukryte drogi gruntowe i ścieżki (decyzja Adriana 16.12: nie jeździmy nimi, nie pokazujemy), większe ikony świateł i znaków.
Użycie: python3 STYLE-1.0.5.py KATALOG_WEJSCIOWY KATALOG_WYJSCIOWY   (w katalogu: style-*.json, sprite{,@2x}.{json,png}). Python 3.9+, Pillow.
Idempotentny na pliku wejściowym; nie zmienia nazw warstw (aplikacja filtruje signals i dod-znaki-ikona do korytarza trasy)."""
import json,os,shutil,sys
from PIL import Image,ImageDraw
SRC,DST=sys.argv[1],sys.argv[2];os.makedirs(DST,exist_ok=True)
LABEL_SCALE=1.2          # nazwy ulic
ICON_SCALE=1.3           # ikony świateł i znaków w widoku jazdy
VARIANTS=['moto-day','moto-night','car-day','car-night']
SHIELDS={'red':((200,16,46),(255,255,255)),'yellow':((242,194,0),(17,17,17)),'green':((27,127,59),(255,255,255))}
def shield_png(px,fill,border):
    S=4;n=20*px;r=4*px;img=Image.new('RGBA',(n*S,n*S),(0,0,0,0));d=ImageDraw.Draw(img);b=int(1.6*px*S)
    d.rounded_rectangle([0,0,n*S-1,n*S-1],radius=r*S,fill=(20,20,20,140))
    o=int(0.8*px*S);d.rounded_rectangle([o,o,n*S-1-o,n*S-1-o],radius=(r-1)*S,fill=border+(255,))
    d.rounded_rectangle([o+b,o+b,n*S-1-o-b,n*S-1-o-b],radius=max(1,(r-2))*S,fill=fill+(255,))
    return img.resize((n,n),Image.LANCZOS)
def add_sprites():
    for suf,px in(('',1),('@2x',2)):
        js=json.load(open(os.path.join(SRC,'sprite%s.json'%suf)));im=Image.open(os.path.join(SRC,'sprite%s.png'%suf)).convert('RGBA')
        names=['shield-'+k for k in SHIELDS];n=20*px;x=max(v['x']+v['width'] for v in js.values()) if js else 0
        W=max(im.width,x+n*len(names));out=Image.new('RGBA',(W,im.height),(0,0,0,0));out.paste(im,(0,0))
        for k,(f,b) in SHIELDS.items():
            nm='shield-'+k
            if nm in js:continue
            out.paste(shield_png(px,f,b),(x,0))
            js[nm]={'x':x,'y':0,'width':n,'height':n,'pixelRatio':px,'stretchX':[[6*px,14*px]],'stretchY':[[6*px,14*px]],'content':[5*px,5*px,15*px,15*px]};x+=n
        out.save(os.path.join(DST,'sprite%s.png'%suf),optimize=True)
        json.dump(js,open(os.path.join(DST,'sprite%s.json'%suf),'w'),separators=(',',':'),sort_keys=True)
def first_ref():
    r=['get','ref'];i=['index-of',';',r]
    return ['slice',r,0,['case',['>',i,0],i,['length',r]]]
def kind():
    f=first_ref()
    return ['match',['slice',f,0,1],['A','S'],'red','E','green',['case',['>=',['length',f],3],'yellow','red']]
def scale_icon(expr,k):
    if isinstance(expr,(int,float)):return round(expr*k,3)
    if isinstance(expr,list) and expr and expr[0]=='interpolate':
        return expr[:3]+[x if i%2==0 else scale_icon(x,k) for i,x in enumerate(expr[3:])]
    return expr
def patch(d,log,variant=''):
    for l in d['layers']:
        i=l['id']
        if i=='road-names' and l['type']=='symbol':
            # 17.12 (zgloszenie z jazdy: nazwy ulic za male i blade): wiekszy rozmiar, ciemniejszy tekst w dzien, grubsza obwodka
            ly=l.setdefault('layout',{});pa=l.setdefault('paint',{})
            ly['text-size']=scale_icon(ly.get('text-size',18),LABEL_SCALE) if not isinstance(ly.get('text-size'),list) else ly['text-size']
            if isinstance(ly.get('text-size'),(int,float)):pass
            if variant.endswith('day'):pa['text-color']='#1a1816';pa['text-halo-color']='#ffffff'
            pa['text-halo-width']=3;pa['text-halo-blur']=0.5;log.append(i+': wiekszy tekst, obwodka 3')
            continue
        if i.startswith('road-ref-') and l['type']=='symbol':
            ly=l.setdefault('layout',{});pa=l.setdefault('paint',{});kd=kind()
            ly.update({'icon-image':['concat','shield-',kd],'icon-text-fit':'both','icon-text-fit-padding':[1,4,1,4],'icon-rotation-alignment':'viewport',
                       'text-rotation-alignment':'viewport','icon-padding':6,'text-size':min(14,ly.get('text-size',14)),'icon-allow-overlap':False})
            pa['text-color']=['case',['==',kd,'yellow'],'#111111','#ffffff'];pa['text-halo-width']=0;pa.pop('text-halo-color',None);log.append(i+': tarcza')
        elif i in('beta-track','dod-gruntowe'):
            l.setdefault('layout',{})['visibility']='none';log.append(i+': ukryte (visibility none; id zostaje)')
        elif l.get('source-layer')=='znaki':
            # 17.12 (decyzja Adriana): znak „Ustap pierwszenstwo” (give_way) nie jest rysowany; STOP, przejazd kolejowy i brod zostaja
            f=l.get('filter')
            if isinstance(f,list) and len(f)==3 and f[0]=='in' and isinstance(f[2],list) and f[2][:1]==['literal']:
                f[2]=['literal',[x for x in f[2][1] if x!='give_way']];log.append(i+': bez give_way')
            elif isinstance(f,list) and f[:1]==['==']:pass          # warstwa i tak wylaczona (__brak__)
            elif f is not None:l['filter']=['all',f,['!=',['get','k'],'give_way']];log.append(i+': bez give_way')
            if i=='dod-znaki-ikona':ly=l['layout'];ly['icon-size']=scale_icon(ly['icon-size'],ICON_SCALE);log.append(i+': ikony x%s'%ICON_SCALE)
        elif i in('signals','dod-znaki-ikona'):
            ly=l['layout'];ly['icon-size']=scale_icon(ly['icon-size'],ICON_SCALE);log.append(i+': ikony x%s'%ICON_SCALE)
add_sprites();allnames=set(json.load(open(os.path.join(DST,'sprite.json'))))
for v in VARIANTS:
    d=json.load(open(os.path.join(SRC,'style-%s.json'%v)));log=[];patch(d,log,v)
    ids=[l['id'] for l in d['layers']]
    assert len(ids)==len(set(ids)),'zduplikowane id'
    for l in d['layers']:
        im=(l.get('layout') or {}).get('icon-image')
        if im and isinstance(im,str):assert im in allnames,'brak ikony '+im
    json.dump(d,open(os.path.join(DST,'style-%s.json'%v),'w'),ensure_ascii=False,separators=(',',':'));open(os.path.join(DST,'style-%s.json'%v),'a').write('\n')
    print(v,'; '.join(log))
shutil.copyfile(os.path.join(DST,'style-moto-day.json'),os.path.join(DST,'style.json'))
print('GOTOWE ->',DST)
