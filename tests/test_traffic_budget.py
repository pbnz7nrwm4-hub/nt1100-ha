import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "nt1100_jazdy"))
import concurrent.futures
from datetime import datetime,timezone
import multiprocessing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from traffic_budget import Limit, TrafficBudget

def ts(y,m,d):return datetime(y,m,d,tzinfo=timezone.utc).timestamp()
def process_reserve(path):
    return TrafficBudget(path,{'here':Limit('shared',30)},clock=lambda:ts(2026,12,6)).reserve('here','routing').allowed

class BudgetTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.p=Path(self.tmp.name)/'budget.db';self.now=ts(2026,12,6)
    def budget(self,limits=None,init=True):
        b=TrafficBudget(self.p,limits or {'tomtom':Limit('accountA',3,2),'here':Limit('accountB',5,4,1)},clock=lambda:self.now)
        if init:b.initialize_empty()
        return b
    def test_total_and_daily(self):
        b=self.budget();self.assertTrue(b.reserve('tomtom','routing').allowed);self.assertTrue(b.reserve('tomtom','incidents').allowed);self.assertEqual(b.reserve('tomtom','routing').reason,'daily_limit');self.now=ts(2026,12,7);self.assertTrue(b.reserve('tomtom','incidents').allowed);self.assertEqual(b.reserve('tomtom','routing').reason,'monthly_limit')
    def test_kind_and_provider_isolation(self):
        b=self.budget();self.assertTrue(b.reserve('here','incidents').allowed);self.assertEqual(b.reserve('here','incidents').reason,'kind_limit');self.assertTrue(b.reserve('here','routing').allowed);self.assertEqual(b.reserve('tomtom','incidents').monthly_used,1)
    def test_persistence(self):
        self.budget().reserve('tomtom','routing');self.assertEqual(self.budget(init=False).reserve('tomtom','routing').monthly_used,2)
    def test_month_rollover(self):
        b=self.budget();b.reserve('tomtom','routing');self.now=ts(2027,1,1);self.assertEqual(b.reserve('tomtom','routing').monthly_used,1)
    def test_clock_rollback(self):
        b=self.budget();b.reserve('tomtom','routing');self.now=ts(2026,12,5);self.assertEqual(b.reserve('tomtom','routing').reason,'clock_rollback')
    def test_zero_limit_no_request(self):
        b=self.budget({'here':Limit('shared',0)});self.assertEqual(b.reserve('here','routing').reason,'monthly_limit')
    def test_missing_and_corrupt_store(self):
        b=self.budget(init=False);self.assertEqual(b.reserve('here','routing').reason,'store_unavailable');self.assertFalse(self.p.exists());self.p.write_text('broken');self.assertEqual(b.reserve('here','routing').reason,'store_unavailable')
    def test_policy_mismatch(self):
        self.budget();b=self.budget({'here':Limit('shared',100)},False);self.assertEqual(b.reserve('here','routing').reason,'policy_mismatch')
    def test_no_reinitialize(self):
        b=self.budget();b.reserve('here','routing');self.assertRaises(FileExistsError,b.initialize_empty)
    def test_unconfigured(self):
        b=self.budget();self.assertEqual(b.reserve('foo','routing').reason,'unconfigured');self.assertEqual(b.reserve('here','foo').reason,'unconfigured')
    def test_concurrent_threads(self):
        b=self.budget({'here':Limit('shared',19)});f=lambda _:b.reserve('here','incidents').allowed
        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as e:self.assertEqual(sum(e.map(f,range(80))),19)
    def test_concurrent_processes(self):
        self.budget({'here':Limit('shared',30)})
        with multiprocessing.get_context('spawn').Pool(4) as p:self.assertEqual(sum(p.map(process_reserve,[self.p]*70)),30)
    def test_failed_attempt_not_refunded(self):
        b=self.budget({'here':Limit('shared',1)});self.assertTrue(b.reserve('here','routing').allowed);self.assertEqual(b.reserve('here','routing').reason,'monthly_limit')
    def test_invalid_limit(self):
        for n in (-1,True,1.5,None):
            with self.assertRaises(ValueError):Limit('shared',n)
    def test_symlink_not_opened(self):
        b=self.budget();target=self.p.with_suffix('.actual');self.p.rename(target);self.p.symlink_to(target);self.assertEqual(b.reserve('here','routing').reason,'store_unavailable')

if __name__=='__main__':unittest.main()
