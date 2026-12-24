"""Odcinkowy pomiar prędkości na trasie z dodatku: liczy się tylko początek, a po nim koniec tej samej pary (22.12.2026).

Uruchomienie: python3 -m unittest tests.test_odcinek_kolejnosc
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "nt1100_jazdy"))
import nav  # noqa: E402
import ntt  # noqa: E402

C, S, E = ntt.P_CAMERA, ntt.P_SECTION_START, ntt.P_SECTION_END


def p(idx, kind, pair=0, limit=70):
    return {"idx": idx, "type": kind, "limit": limit, "pair": pair}


def kinds(cams):
    return [(c["idx"], c["type"], c["pair"]) for c in cams]


class SectionOrderTest(unittest.TestCase):
    def test_poczatek_potem_koniec_zostaje(self):
        self.assertEqual(kinds(nav.sections_in_order([p(250, E, 7), p(100, S, 7)])), [(100, S, 7), (250, E, 7)])

    def test_drugi_kierunek_koniec_przed_poczatkiem_odpada(self):
        # to był błąd: oba końce „na trasie”, więc odcinek zostawał i ekran liczył go do końca trasy
        self.assertEqual(nav.sections_in_order([p(100, E, 7), p(250, S, 7)]), [])

    def test_sam_poczatek_i_sam_koniec_odpadaja(self):
        self.assertEqual(nav.sections_in_order([p(100, S, 7), p(300, E, 8)]), [])

    def test_fotoradar_zawsze_zostaje(self):
        out = nav.sections_in_order([p(100, E, 7), p(40, C), p(250, S, 7), p(400, C)])
        self.assertEqual(kinds(out), [(40, C, 0), (400, C, 0)])

    def test_dwie_jezdnie_zostaje_tylko_nasza(self):
        # nasza para 1: początek 100, koniec 200; cudza para 2: koniec 101, początek 201
        out = nav.sections_in_order([p(100, S, 1), p(101, E, 2), p(200, E, 1), p(201, S, 2)])
        self.assertEqual(kinds(out), [(100, S, 1), (200, E, 1)])

    def test_ten_sam_punkt_trasy_to_nie_kolejnosc(self):
        self.assertEqual(nav.sections_in_order([p(100, S, 7), p(100, E, 7)]), [])

    def test_dwa_odcinki_tej_samej_pary_kazdy_ze_swoim_koncem(self):
        out = nav.sections_in_order([p(10, S, 3), p(20, E, 3), p(30, S, 3), p(40, E, 3)])
        self.assertEqual(kinds(out), [(10, S, 3), (20, E, 3), (30, S, 3), (40, E, 3)])


if __name__ == "__main__":
    unittest.main()
