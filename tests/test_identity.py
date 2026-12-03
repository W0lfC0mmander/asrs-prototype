import unittest
from asrs import identity


class IdentityTests(unittest.TestCase):
    def test_normalize_z_handles_ocr_reading_Z_as_2(self):
        self.assertEqual(identity.normalize_z("Z12345678"), "Z12345678")
        self.assertEqual(identity.normalize_z("212345678"), "Z12345678")     # 9 digits: leading Z read as 2
        self.assertEqual(identity.normalize_z("Z1234"), None)
        self.assertEqual(identity.normalize_z(""), None)
        self.assertEqual(identity.normalize_z(None), None)

    def test_clean_name(self):
        self.assertEqual(identity.clean_name("Jane  Doe (She/Her)"), "jane doe")
        self.assertEqual(identity.clean_name("D'Arcy O-Neil 3"), "d'arcy o-neil")

    def test_roster_resolution_order(self):
        rows = [{"name": "Jane Doe", "z": "Z11111111"}, {"name": "John Smith", "z": "Z22222222"}]
        r = identity.Roster(rows)
        self.assertEqual(r.resolve({"name": "garbage", "z": "Z22222222"}), "Z22222222")   # Z wins
        self.assertEqual(r.resolve({"name": "Jane Dae", "z": ""}), "Z11111111")           # fuzzy name
        self.assertTrue(r.resolve({"name": "Completely Different", "z": ""}).startswith("N:"))
        self.assertIsNone(r.resolve({"name": "x", "z": ""}))                              # too little to guess


if __name__ == "__main__":
    unittest.main()
