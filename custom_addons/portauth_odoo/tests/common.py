from odoo.addons.portauth_odoo.chain_header import encode_chain
from odoo.tests import HttpCase, tagged

TEST_PASSWORD = "portauth-test"
PLACEHOLDER_JWTS = ["header.root.signature", "header.child.signature", "header.grandchild.signature", "header.leaf.signature"]


@tagged("post_install", "-at_install")
class IngressCase(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.line = cls.env.ref("portauth_odoo.purchase_order_line_standard_keyboard")
        cls.agent = cls._create_user("portauth-agent", agent=True)
        cls.human = cls._create_user("portauth-human", agent=False)
        cls.agent_key = cls._generate_api_key(cls.agent)
        cls.human_key = cls._generate_api_key(cls.human)

    @classmethod
    def _create_user(cls, login, agent):
        group_xml_ids = ["base.group_user", "purchase.group_purchase_user"]
        if agent:
            group_xml_ids.append("portauth_odoo.group_portauth_agent")
        return cls.env["res.users"].create({
            "name": login,
            "login": login,
            "password": TEST_PASSWORD,
            "group_ids": [(6, 0, [cls.env.ref(xml_id).id for xml_id in group_xml_ids])],
        })

    @classmethod
    def _generate_api_key(cls, user):
        return cls.env["res.users.apikeys"].with_user(user).sudo()._generate(None, "ingress test", None)

    def call(self, api_key, model, method, body, chain=None, key=None):
        headers = {
            "Authorization": f"bearer {api_key}",
            "X-Odoo-Database": self.env.cr.dbname,
            "Content-Type": "application/json",
        }
        if chain is not None:
            headers["X-PortAuth-Chain"] = chain
        if key is not None:
            headers["Idempotency-Key"] = key
        return self.url_open(f"/json/2/{model}/{method}", json=body, headers=headers)

    def valid_chain(self):
        return encode_chain(PLACEHOLDER_JWTS)

    def write_body(self, price):
        return {"ids": [self.line.id], "vals": {"price_unit": price}}
