#!/usr/bin/env python3
"""Release gate: exact test counts, no skipped tests, isolated temporary test data."""
import os,re,sys,subprocess,pathlib
root=pathlib.Path(__file__).resolve().parents[1]
env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1',PYTHONPATH=str(root/'nt1100_jazdy'))
env.pop('SUPERVISOR_TOKEN',None)
stages=[('r6',153,['-m','unittest','discover','-s','p1-candidate-tests/tests','-v']),('actual-addon',1,['p1-candidate-tests/tests_actual_addon.py']),('actual-r5',1,['p1-candidate-tests/tests_actual_r5.py']),('r82-saved',30,['-m','unittest','discover','-s','p1-candidate-tests/tests_r82_saved','-v']),('repo',312,['-m','unittest','discover','-s','tests','-v'])]
failed=False
for name,count,args in stages:
 print('TEST '+name,flush=True)
 p=subprocess.run([sys.executable,*args],cwd=root,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=900)
 print(p.stdout,flush=True)
 matches=re.findall(r'^Ran (\d+) tests? in ',p.stdout,re.M)
 ok=p.returncode==0 and matches==[str(count)] and bool(re.search(r'^OK\s*$',p.stdout,re.M)) and not re.search(r'^OK \(',p.stdout,re.M)
 print(f'GATE {name}: {"PASS" if ok else "FAIL"}',flush=True)
 failed|=not ok
if failed:sys.exit(1)
print('RELEASE_GATE: PASS (497 executions, overlapping suites possible)',flush=True)
