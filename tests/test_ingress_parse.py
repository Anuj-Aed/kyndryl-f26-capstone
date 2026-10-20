import base64
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "custom_addons" / "portauth_odoo"))

import ingress  # noqa: E402
from portauth_chain.header import encode_chain  # noqa: E402

CHAIN = "X-PortAuth-Chain"
KEY = "Idempotency-Key"


def valid_chain_header(n_bytes: int | None = None) -> str:
    if n_bytes is None:
        return encode_chain(["a.b.c", "d.e.f", "g.h.i", "j.k.l"])
    return encode_chain(["a" * (n_bytes * 3 // 4 - 4)])


def raw_b64url(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).rstrip(b"=").decode("ascii")


def headers(chain, key="k-1") -> dict:
    out = {CHAIN: chain}
    if key is not None:
        out[KEY] = key
    return out


class ParseHeadersTest(unittest.TestCase):
    def assertRejected(self, supplied, message):
        with self.assertRaises(ingress.IngressError) as ctx:
            ingress.parse_headers(supplied)
        self.assertEqual(str(ctx.exception), message)
        return ctx.exception

    def test_valid_chain_round_trips_in_order(self):
        parsed = ingress.parse_headers(headers(valid_chain_header()))
        self.assertEqual(parsed.chain, ("a.b.c", "d.e.f", "g.h.i", "j.k.l"))
        self.assertEqual(parsed.raw_chain, valid_chain_header())
        self.assertEqual(parsed.idempotency_key, "k-1")

    def test_header_names_are_case_insensitive(self):
        lower = {"x-portauth-chain": valid_chain_header(), "idempotency-key": "k-1"}
        self.assertEqual(ingress.parse_headers(lower).idempotency_key, "k-1")

    def test_missing_chain(self):
        for name, supplied in (("absent", {}), ("empty", {CHAIN: ""})):
            with self.subTest(name):
                self.assertRejected(supplied, "X-PortAuth-Chain missing")

    def test_chain_at_limit_passes(self):
        value = valid_chain_header(32768)
        self.assertEqual(len(value), 32768)
        self.assertEqual(ingress.parse_headers(headers(value)).raw_chain, value)

    def test_chain_over_limit_fails(self):
        self.assertRejected(headers(valid_chain_header(32768) + "A"), "X-PortAuth-Chain exceeds 32768 bytes")

    def test_missing_key(self):
        self.assertRejected(headers(valid_chain_header(), key=None), "Idempotency-Key missing")

    def test_key_too_long_or_with_space(self):
        for key in ("k" * 129, "k 1", "k-1\n"):
            with self.subTest(key=key):
                self.assertRejected(headers(valid_chain_header(), key=key), "Idempotency-Key invalid")

    def test_chain_not_base64url(self):
        self.assertRejected(headers("not*base64url"), "X-PortAuth-Chain is not base64url")

    def test_chain_with_trailing_newline_is_not_base64url(self):
        self.assertRejected(headers(valid_chain_header() + "\n"), "X-PortAuth-Chain is not base64url")

    def test_deeply_nested_json_is_rejected_not_crashed(self):
        value = raw_b64url("[" * 24000)
        self.assertLess(len(value), ingress.MAX_HEADER_BYTES)
        self.assertRejected(headers(value), "X-PortAuth-Chain is not a JSON array of strings")

    def test_chain_not_array_of_strings(self):
        for text in ('{"a":1}', "[1,2]"):
            with self.subTest(text=text):
                self.assertRejected(headers(raw_b64url(text)), "X-PortAuth-Chain is not a JSON array of strings")

    def test_empty_array_is_rejected(self):
        self.assertRejected(headers(encode_chain([])), "X-PortAuth-Chain is empty")

    def test_messages_never_echo_values(self):
        cases = [
            headers("not*base64url"),
            headers(raw_b64url('{"a":1}')),
            headers(raw_b64url("[1,2]")),
            headers(encode_chain([])),
            headers(valid_chain_header(32768) + "A"),
            headers(valid_chain_header(), key="k" * 129),
            headers(valid_chain_header(), key="k 1"),
            headers(valid_chain_header(), key="k-1\n"),
            headers(valid_chain_header() + "\n"),
            headers(raw_b64url("[" * 24000)),
        ]
        for supplied in cases:
            with self.subTest(supplied=supplied[CHAIN][:20], key=supplied.get(KEY)):
                with self.assertRaises(ingress.IngressError) as ctx:
                    ingress.parse_headers(supplied)
                for value in supplied.values():
                    self.assertNotIn(value, str(ctx.exception))

    def test_codec_copy_is_identical(self):
        self.assertEqual(
            (ROOT / "custom_addons" / "portauth_odoo" / "chain_header.py").read_bytes(),
            (ROOT / "portauth_chain" / "header.py").read_bytes(),
        )


if __name__ == "__main__":
    unittest.main()
