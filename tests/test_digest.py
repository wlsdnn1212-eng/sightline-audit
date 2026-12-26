"""Digest / canonical JSON tests."""

from __future__ import annotations

import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from sightline.digest import canonical_json, record_digest, sha256_hex  # noqa: E402


class TestDigest(unittest.TestCase):
    def test_canonical_is_order_independent(self):
        a = {"b": 1, "a": {"y": [1, 2], "x": "z"}}
        b = {"a": {"x": "z", "y": [1, 2]}, "b": 1}
        self.assertEqual(canonical_json(a), canonical_json(b))
        self.assertEqual(canonical_json(a), '{"a":{"x":"z","y":[1,2]},"b":1}')

    def test_sha256_known_vector(self):
        self.assertEqual(sha256_hex("abc"),
                         "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")

    def test_record_digest_ignores_its_own_field(self):
        rec = {"decision_id": "PR-1", "outcome": "ALLOWED", "n": 4890}
        d1 = record_digest(rec)
        rec2 = dict(rec, digest=d1)
        self.assertEqual(record_digest(rec2), d1)
        rec2["n"] = 4891
        self.assertNotEqual(record_digest(rec2), d1)

    def test_unicode_is_kept_raw(self):
        s = canonical_json({"k": "USD — wheels ✓"})
        self.assertIn("—", s)
        self.assertIn("✓", s)


if __name__ == "__main__":
    unittest.main()
