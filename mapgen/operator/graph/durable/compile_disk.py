#!/usr/bin/env python3
import argparse,hashlib,json,pathlib,sys
from zoneinfo import ZoneInfo
P=pathlib.Path;H=P(__file__).resolve().parent
sys.path[:0]=[str(H),str(H/'code/generator')]
from storage import Storage
from osm_graph2 import run

WARN_POLICY={'id':'GATE-WARN-20261214','decision':'Adrian 14.12.2026 (karty 22:03Z 13.12 i 10:48Z 14.12)','relations':'blad restrykcji skretu lub brak czlonka w wyciagu: relacja pomijana z ostrzezeniem','ways':'droga z nieobslugiwanym dostepem/limitem: krawedzie zamkniete dla tras (access_mask 0), klasa nieznana: bez krawedzi','map':{'BLOCK_SOURCE_RELATION':'WARN_RELATION_IGNORED','BLOCK_ACCESS_POLICY':'WARN_WAY_CLOSED_UNMODELED','BLOCK_CLASS_MAPPING':'WARN_WAY_EXCLUDED_CLASS_UNMAPPED'}}
def main():
 p=argparse.ArgumentParser();p.add_argument('--xml',required=True);p.add_argument('--out',required=True);p.add_argument('--source',required=True);p.add_argument('--start',type=int,required=True);p.add_argument('--end',type=int,required=True);p.add_argument('--tzif',required=True);p.add_argument('--scratch',required=True);a=p.parse_args()
 with open(a.tzif,'rb') as f:tz=ZoneInfo.from_file(f,key='Europe/Warsaw')
 # This compiler only creates a ledger/IR. No emission or production path.
 with Storage(a.scratch) as db:
  result=run(a.xml,a.out,json.loads(P(a.source).read_text()),a.start,a.end,tz,source_resolution=True,ledger_only=True,tzif_sha256=hashlib.sha256(P(a.tzif).read_bytes()).hexdigest(),storage=db,warn_policy=WARN_POLICY)
 print(json.dumps(result,sort_keys=True),flush=True)
if __name__=='__main__':main()
