import json,sys,pathlib,shutil
HERE=pathlib.Path(__file__).resolve().parent
def signs_to_sprite(d):
 """14.12 (Adrian + wątek Apex): parkingi, znaki i światła jako ikony ze sprite'a. Id 'parking', 'parking-p', 'dod-znaki', 'dod-znaki-napis', 'signals' zostają."""
 d['sprite']='__SPRITE__';L=d['layers'];ids=[l['id'] for l in L]
 for i in ('parking','parking-p','dod-znaki','dod-znaki-napis','signals'):
  if i not in ids:sys.exit('sprite: brak warstwy '+i)
 k=lambda i:L[ids.index(i)]
 sz=lambda z0,v0,z1,v1:['interpolate',['linear'],['zoom'],z0,v0,z1,v1]
 pk=k('parking');pk.clear();pk.update({'id':'parking','type':'symbol','source':'apex','source-layer':'poi','minzoom':16,'filter':['==',['get','amenity'],'parking'],'layout':{'icon-image':'sign-d18','icon-size':sz(16,0.7,18,0.9),'icon-allow-overlap':False,'icon-ignore-placement':False}})
 pp=k('parking-p');pp.clear();pp.update({'id':'parking-p','type':'symbol','source':'apex','source-layer':'poi','minzoom':16,'filter':['==',['get','amenity'],'parking'],'layout':{'text-field':'','text-font':['Noto Sans Bold'],'text-size':1,'text-allow-overlap':False,'text-ignore-placement':False}})
 sg=k('signals');sg.clear();sg.update({'id':'signals','type':'symbol','source':'apex','source-layer':'poi','minzoom':15,'filter':['==',['get','highway'],'traffic_signals'],'layout':{'icon-image':'sign-signal','icon-size':sz(15,0.5,18,0.85),'icon-allow-overlap':False,'icon-ignore-placement':False}})
 # bród: ikona ze sprite zamiast znaku tekstowego (brak glifu U+2248 w Noto Sans Bold powodował błąd ładowania zakresu 8704-8959)
 zi={'id':'dod-znaki-ikona','type':'symbol','source':'apex','source-layer':'znaki','minzoom':15,'filter':['in',['get','k'],['literal',['stop','give_way','level_crossing','ford']]],'layout':{'icon-image':['match',['get','k'],'stop','sign-b20','give_way','sign-a7','level_crossing','sign-g3','ford','sign-ford','sign-a7'],'icon-size':sz(15,0.65,18,0.85),'icon-allow-overlap':True,'icon-ignore-placement':True}}
 k('dod-znaki')['filter']=['==',['get','k'],'__brak__']      # stare kółka wyłączone, id zostaje dla aplikacji
 nap=k('dod-znaki-napis');nap['filter']=['==',['get','k'],'__brak__'];nap['layout']['text-field']=''
 L.insert(ids.index('dod-znaki-napis')+1,zi)

root=pathlib.Path(sys.argv[1]);
for variant in ('moto-day','moto-night','car-day','car-night'):
 p=root/f'style-{variant}.json';d=json.loads(p.read_text());night=variant.endswith('night'); layers=d['layers']; pos=next(i for i,l in enumerate(layers) if l['id']=='places')
 extra=[]
 for level,z,width,col in [(7,9,0.65,'#8190a3'),(6,7,1.05,'#9878ae'),(4,4,1.45,'#9b6687'),(2,0,2.0,'#a46b7d')]:
  extra.append({'id':f'prg-boundary-{level}','type':'line','source':'apex','source-layer':'prg','minzoom':z,'filter':['==',['get','level'],level],'paint':{'line-color':col if not night else '#99a6bb','line-width':width,'line-opacity':0.82,'line-dasharray':[4,2]}})
 for level,z in [(4,6),(6,9),(7,11)]:
  extra.append({'id':f'prg-name-{level}','type':'symbol','source':'apex','source-layer':'prg','minzoom':z,'filter':['==',['get','level'],level],'layout':{'symbol-placement':'line','text-field':['get','name'],'text-font':['Noto Sans Regular'],'text-size':11,'symbol-spacing':450},'paint':{'text-color':'#cbd5e1' if night else '#525966','text-halo-color':'#20262f' if night else '#ffffff','text-halo-width':1}})
 layers[pos:pos]=extra;d['sources']['apex']['attribution']+=' · PRG/GUGiK';signs_to_sprite(d);p.write_text(json.dumps(d,ensure_ascii=False,separators=(',',':'))+'\n')
(root/'style.json').write_bytes((root/'style-moto-day.json').read_bytes())
for n in ('sprite.json','sprite.png','sprite@2x.json','sprite@2x.png'):shutil.copyfile(HERE/'assets/sprite'/n,root/n)
