"""Acceptance runner for the D1-owned adapter. Does not run the Python reference as D1.
D1 adapter interface: executable --fixture ABS_DIR --case ABS_JSON; JSON on stdout.
"""
import argparse,json,subprocess,tempfile,hashlib,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]/'fixtures'
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def main():
    p=argparse.ArgumentParser();p.add_argument('adapter',type=Path);p.add_argument('--report',type=Path,required=True);p.add_argument('--timeout',type=int,default=30);a=p.parse_args();exe=a.adapter.resolve();cases=json.loads((ROOT/'cases.json').read_text());rows=[]
    with tempfile.TemporaryDirectory() as td:
        f=Path(td)/'case.json'
        for c in cases:
            f.write_text(json.dumps(c));start=time.monotonic();row={'id':c['id'],'fixture':c['fixture'],'expected':c['expected']}
            try:
                x=subprocess.run([str(exe),'--fixture',str((ROOT/c['fixture']).resolve()),'--case',str(f)],capture_output=True,text=True,timeout=a.timeout,check=True);got=json.loads(x.stdout);row['result']=got
                assert got['id']==c['id'] and got['status']==c['expected'],'status/id mismatch'
                if c['operation']=='route':
                    for mode in ('full','overlay'):
                        q=got[mode];assert q['status']==c['expected'],mode+' status'
                        if c['expected']=='PASS':assert q['length_m']==c['expected_length_m'] and q['edge_ids']==c['edges'],mode+' route'
                if c['operation']=='chunks' and c['expected']=='PASS':assert got['edge_ids']==c['edges'] and got['context_preserved'] is True,'missing state receipt'
                row['verdict']='PASS'
            except Exception as e:row['verdict']='FAIL';row['error']=str(e)
            row['ms']=round((time.monotonic()-start)*1000,2);rows.append(row);print(row['verdict'],c['fixture'],c['id'],flush=True)
    report={'adapter_sha256':sha(exe),'cases_sha256':sha(ROOT/'cases.json'),'count':len(rows),'pass':sum(x['verdict']=='PASS' for x in rows),'fail':sum(x['verdict']=='FAIL' for x in rows),'results':rows,'publication_authorized':False}
    a.report.write_text(json.dumps(report,indent=2)+'\n');return int(report['fail']>0)
if __name__=='__main__':raise SystemExit(main())
