"""Nagłówek pliku sieci .nto: bajt 15 = kara za dystans „szybko” (D11 Apex: rdzeń odrzuca paczkę z wartością ≠ 30)."""
import importlib.util
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "nt1100_jazdy"))
import nav  # noqa: E402

_spec = importlib.util.spec_from_file_location("siec", os.path.join(HERE, "..", "silnik-tras", "siec.py"))
siec = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(siec)


class NaglowekNto(unittest.TestCase):
    def test_rozmiar_i_bajt_15(self):
        self.assertEqual(24, siec.OHEAD.size)
        d = siec.OHEAD.pack(b"NTO1", 1, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, siec.DI_SZYBKO, 5000, 19000)
        self.assertEqual(30, d[15])
        self.assertEqual(b"NTO1", d[:4])

    def test_zgodne_z_dodatkiem(self):
        self.assertEqual(nav.DI_SZYBKO, siec.DI_SZYBKO)
        self.assertEqual(nav.DI_SZYBKO, siec.prm({"variant": 1, "avoid": 0})["di"])


if __name__ == "__main__":
    unittest.main()
