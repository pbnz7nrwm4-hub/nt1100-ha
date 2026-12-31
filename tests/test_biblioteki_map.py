#!/usr/bin/env python3
"""N-04, N-05 (audyt 31.12.2026): biblioteki map leżą u nas, w poprawionej wersji i bez zmian po drodze; strony nie ciągną kodu z internetu."""
import hashlib
import os
import re
import unittest

HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SUMY = {
    "stacja/www/bib/maplibre-gl-csp-worker.js": "9d8ef67b8256bc25aa88b5b8c631900b9888e96f0234f8931cf8c379892693c3",
    "stacja/www/bib/maplibre-gl-csp.js": "84987c504d47a61a9576bb7b9f16b6006327b0c49f02500e85bfb1f2dc306194",
    "stacja/www/bib/pmtiles.js": "367c19f8936d1d6c1b1820b0dee053f793fc29277655c3e471f5ed4d37b5f045",
    "stacja/www/bib/maplibre-gl.css": "ab1e70d59ec40465bae7e7030da2f3ccf28133fd502e62bd598eefbadfd7a732",
    "nt1100_jazdy/www/bib/leaflet-maplibre-gl.js": "1e6cf8cb3eb5fd909879aa1bf36a383fb506c9a5b2dbbfababce65a294dd1fcb",
    "nt1100_jazdy/www/bib/leaflet.js": "dc71f8a6880bc3ca1bd9fa8dc5f1af48c702dc510b0a78240a07c5feed7ce935",
    "nt1100_jazdy/www/bib/maplibre-gl.js": "053a93bf8097277a8078d597a10e30ee044a513ac510f4dcb2c5159134bba9e6",
    "nt1100_jazdy/www/bib/leaflet.css": "a7837102824184820dfa198d1ebcd109ff6d0ff9a2672a074b9a1b4d147d04c6",
    "nt1100_jazdy/www/bib/maplibre-gl.css": "ab1e70d59ec40465bae7e7030da2f3ccf28133fd502e62bd598eefbadfd7a732",
}


class Biblioteki(unittest.TestCase):
    def test_sumy(self):
        for p, s in SUMY.items():
            with open(os.path.join(HERE, p), "rb") as f:
                self.assertEqual(hashlib.sha256(f.read()).hexdigest(), s, p)
        for k in ("stacja/www/bib", "nt1100_jazdy/www/bib"):
            self.assertEqual({k + "/" + n for n in os.listdir(os.path.join(HERE, k)) if n != "LICENCJE.txt"}, {p for p in SUMY if p.startswith(k)})

    def test_wersja_z_poprawka(self):
        """CVE-2026-85061 poprawiono w MapLibre 5.24.1."""
        for p in SUMY:
            if "maplibre-gl" in p and p.endswith(".js") and "worker" not in p and "leaflet" not in p:
                with open(os.path.join(HERE, p), encoding="utf-8") as f:
                    self.assertIn("5.24.1", f.read(300) , p)

    def test_strony_nie_laduja_kodu_z_internetu(self):
        for p in ("stacja/www/podglad.html", "stacja/www/apex.html", "nt1100_jazdy/www/index.html", "nt1100_jazdy/www/nav.js", "nt1100_jazdy/www/p1-library.html"):
            with open(os.path.join(HERE, p), encoding="utf-8") as f:
                t = f.read()
            self.assertEqual(re.findall(r"""https?://[^\s"'`]+\.(?:js|css)\b""", t), [], p)
            self.assertNotRegex(t, r"unpkg\.com|cdnjs\.|jsdelivr\.")


if __name__ == "__main__":
    unittest.main()
