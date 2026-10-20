from .common import IngressCase


class TestHumanTraffic(IngressCase):
    def test_human_write_without_headers_succeeds(self):
        response = self.call(self.human_key, "purchase.order.line", "write", self.write_body(51.0))
        self.assertEqual(response.status_code, 200, response.text)
        self.line.invalidate_recordset()
        self.assertEqual(self.line.price_unit, 51.0)

    def test_human_write_with_chain_is_ignored(self):
        response = self.call(self.human_key, "purchase.order.line", "write", self.write_body(52.0),
                             chain=self.valid_chain(), key="k-1")
        self.assertEqual(response.status_code, 200, response.text)
