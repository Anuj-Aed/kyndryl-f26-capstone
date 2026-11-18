import unittest

from portauth_chain.json_display import pretty_json


class JsonDisplayTests(unittest.TestCase):
    def test_compact_json_is_indented_and_sorted(self):
        self.assertEqual(pretty_json('{"z":1,"a":{"b":2}}'), '{\n  "a": {\n    "b": 2\n  },\n  "z": 1\n}')

    def test_native_json_values_are_formatted(self):
        self.assertEqual(pretty_json([{"allowed": True}]), '[\n  {\n    "allowed": true\n  }\n]')

    def test_empty_and_legacy_non_json_values_remain_safe(self):
        self.assertEqual(pretty_json(None), "")
        self.assertEqual(pretty_json(""), "")
        self.assertEqual(pretty_json("legacy response"), "legacy response")


if __name__ == "__main__":
    unittest.main()
