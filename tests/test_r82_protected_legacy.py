"""R8.2: protected_legacy honours effective_saved (explicit library_user_saved keeps a technical route protected)."""
import os, sys, threading, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'nt1100_jazdy'))
import route_v2_integration as rvi


class FakeNav:
    def __init__(self, row):
        self.lock = threading.RLock(); self.state = {}; self._row = row
    def index(self): return {'routes': [self._row], 'current': None}


class ProtectedLegacyTest(unittest.TestCase):
    def test_technical_unsaved_is_not_protected(self):
        self.assertFalse(rvi.protected_legacy(FakeNav({'id': 5, 'zapisana': False}), 5))

    def test_user_saved_technical_is_protected(self):
        self.assertTrue(rvi.protected_legacy(FakeNav({'id': 5, 'zapisana': False, 'library_user_saved': True}), 5))

    def test_saved_is_protected(self):
        self.assertTrue(rvi.protected_legacy(FakeNav({'id': 5, 'zapisana': True}), 5))


if __name__ == '__main__':
    unittest.main()
