#!/usr/bin/env python3
"""Release gate: exact test counts, no skipped tests, isolated temporary test data."""
import os,re,sys,subprocess,pathlib
root=pathlib.Path(__file__).resolve().parents[1]
env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1',PYTHONPATH=str(root/'nt1100_jazdy'))
env.pop('SUPERVISOR_TOKEN',None)
stages=[('r6',153,['-m','unittest','discover','-s','p1-candidate-tests/tests','-v']),('actual-addon',1,['p1-candidate-tests/tests_actual_addon.py']),('actual-r5',1,['p1-candidate-tests/tests_actual_r5.py']),('r82-saved',30,['-m','unittest','discover','-s','p1-candidate-tests/tests_r82_saved','-v']),('repo',358,['-m','unittest','discover','-s','tests','-v'])]
failed=False
for name,count,args in stages:
 print('TEST '+name,flush=True)
 p=subprocess.run([sys.executable,*args],cwd=root,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=900)
 print(p.stdout,flush=True)
 matches=re.findall(r'^Ran (\d+) tests? in ',p.stdout,re.M)
 ok=p.returncode==0 and matches==[str(count)] and bool(re.search(r'^OK\s*$',p.stdout,re.M)) and not re.search(r'^OK \(',p.stdout,re.M)
 print(f'GATE {name}: {"PASS" if ok else "FAIL"}',flush=True)
 failed|=not ok
# Node: syntax of the real UI file and the executed routesCard logic test. No skip: missing node is a FAIL.
for name,args,marker in (('node-syntax',['--check','nt1100_jazdy/www/nav.js'],None),('node-library-ui',['tests/test_library_ui.cjs'],'LIBRARY_UI: PASS')):
 print('TEST '+name,flush=True)
 try:p=subprocess.run(['node',*args],cwd=root,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=300);out,rc=p.stdout,p.returncode
 except OSError as e:out,rc=str(e),127
 print(out,flush=True)
 ok=rc==0 and (marker is None or re.search('^'+re.escape(marker)+r'\s*$',out,re.M) is not None)
 print(f'GATE {name}: {"PASS" if ok else "FAIL"}',flush=True)
 failed|=not ok
if failed:sys.exit(1)
print('RELEASE_GATE: PASS (543 Python executions, overlapping suites possible; + Node syntax and routesCard logic)',flush=True)
