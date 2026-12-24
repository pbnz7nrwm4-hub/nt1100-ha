"""Stacja „Bliska” przy stacji innej marki (ten sam plac) nie jest osobnym wpisem (18.12: zgłoszone przez Adriana)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "operator", "legacy-durable"))
import poi_engine as P  # noqa: E402


def rec(key, src, name, brand, lat, lon, addr):
    return dict(key=key, source=src, category_id=10, subtype="fuel", name=name, brand=brand, lat=lat, lon=lon, address=addr,
                city="Bieruń", status="unknown", observed_at=None, confidence=0.9 if src == "overture" else None,
                access="unknown", fee="unknown", restrictions=None,
                provenance=[{"source": src, "record_id": key, "dataset": src, "provider": "x", "release": "r"}])


class BliskaTest(unittest.TestCase):
    def test_bliska_obok_orlenu_wylaczona_a_odlegla_zostaje(self):
        rs = [rec("osm:1", "osm", "Bliska", "Bliska", 50.0800, 19.0000, "Oświęcimska 422"),
              rec("overture:2", "overture", "0321 ORLEN - Bieruń", "ORLEN", 50.08025, 19.0003, "422 Oświęcimska"),
              rec("osm:3", "osm", "Bliska", "Bliska", 50.5, 19.5, "Daleka 1")]
        ents, _reg, _c, dec = P.merge_records(rs)
        self.assertEqual(sorted(e["name"] for e in ents), ["0321 ORLEN - Bieruń", "Bliska"])
        self.assertEqual([d["lat"] for d in dec], [50.0800])
        self.assertTrue(all(e["lat"] != 50.08 for e in ents))

    def test_dwie_rozne_marki_bez_bliskiej_zostaja(self):
        rs = [rec("osm:1", "osm", "Shell", "Shell", 50.0800, 19.0000, "A 1"),
              rec("overture:2", "overture", "ORLEN", "ORLEN", 50.08025, 19.0003, "B 2")]
        ents, _reg, _c, dec = P.merge_records(rs)
        self.assertEqual(len(ents), 2)
        self.assertEqual(dec, [])


if __name__ == "__main__":
    unittest.main()
