import copy
import io
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import jwt
from jwt.algorithms import ECAlgorithm

from portauth_chain.attenuation import check_attenuation
from portauth_chain.keys import public_jwk
from portauth_chain.profiles import AGENTS
from portauth_chain.tokens import decode_unverified
from portauth_chain.wallet import WalletError
from simulation.buyer import accounts_payable, coordinator, payments, procurement
from simulation.clients import IntegrationError
from simulation.events import Events
from simulation.run import execute
from simulation.task import Task
from simulation.tests.provider_support import install_bill_profile_double, request_for
from simulation.tests.support import ServiceDouble


class RoleTests(unittest.TestCase):
    def setUp(self):
        install_bill_profile_double(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.events = Events(Path(tmp.name), io.StringIO())
        self.addCleanup(self.events.close)
        self.backend = ServiceDouble()
        self.request = request_for()
        binding = self.backend.prepare(self.request)
        self.task = Task(scenario=self.request["scenario"], order=self.request["order"], policy=self.request["policy"],
                         proposal=self.request["offer"], binding=binding, backend=self.backend,
                         events=self.events, environ=self.backend.environ)

    def through_procurement(self):
        coordinator.start(self.task)
        self.assertTrue(procurement.amend(self.task))
        self.assertTrue(procurement.submit(self.task))

    def test_outgoing_signers_and_narrowing_are_owned_by_each_sender(self):
        original_binding = copy.deepcopy(self.task.binding)
        original_proposal = copy.deepcopy(self.task.proposal)
        coordinator.start(self.task)
        self.assertEqual(self.backend.calls, [])
        self.assertEqual(len(self.task.chain), 2)
        self.assertEqual(decode_unverified(self.task.chain[-1])["sub"], AGENTS["procurement"])
        procurement.amend(self.task)
        self.assertEqual(len(self.task.chain), 2)
        procurement.submit(self.task)
        self.assertEqual(len(self.task.chain), 3)
        self.assertEqual([a["checkpoint"] for a in self.task.actions], ["amend", "accept"])
        accounts_payable.post(self.task)
        self.assertEqual(len(self.task.chain), 4)
        self.assertEqual(self.task.actions[-1]["checkpoint"], "post")
        full = list(self.task.chain)
        payments.register(self.task)
        payments.remit(self.task)
        self.assertEqual(self.task.chain, full)
        claims = [decode_unverified(token) for token in full]
        for index, sender in enumerate(("coordinator", "procurement", "ap"), start=1):
            decoded = jwt.decode(full[index], ECAlgorithm.from_jwk(json.dumps(public_jwk(self.backend.keys[sender]))),
                                 algorithms=["ES256"], audience="brenner")
            self.assertEqual(decoded["iss"], AGENTS[sender])
            self.assertIsNone(check_attenuation(claims[index - 1], decoded))
            self.assertEqual(decoded["delegatedFrom"], claims[index - 1]["jti"])
            self.assertLessEqual(decoded["exp"], claims[index - 1]["exp"])
        exact_bill = {"type": "StringPatternConstraint", "field": "billId", "matchType": "exact",
                      "pattern": str(self.task.binding["bill_id"])}
        for child in claims[2:]:
            self.assertEqual([c for c in child["constraints"] if c["field"] == "billId"], [exact_bill])
            for baseline in (c for c in claims[0]["constraints"] if c["field"].startswith("authorizationContext.")):
                self.assertIn(baseline, child["constraints"])
        self.assertNotIn("purchase_order:write_line", claims[2]["permissions"])
        self.assertNotIn("vendor_bill:post", claims[3]["permissions"])
        self.assertLessEqual(claims[3]["exp"] - claims[3]["iat"], 1800)
        self.assertEqual(self.task.binding, original_binding)
        self.assertEqual(self.task.proposal, original_proposal)

    def test_invalid_structured_message_stops_before_delegation_or_write(self):
        self.task.proposal["message_id"] = ""
        with self.assertRaises(ValueError):
            coordinator.start(self.task)
        self.assertEqual(len(self.task.chain), 1)
        self.assertEqual(self.backend.calls, [])

    def test_stubbable_mapping_is_used(self):
        from unittest.mock import patch
        coordinator.start(self.task)
        with patch.object(procurement, "map_message_to_product", return_value="unexpected-product"):
            with self.assertRaisesRegex(IntegrationError, "mapping"):
                procurement.amend(self.task)
        self.assertEqual(self.backend.calls, [])

    def test_receiver_never_delegates_with_predecessor_signer(self):
        self.through_procurement()
        with self.assertRaises(WalletError):
            self.task.delegate("procurement", "ap", lambda parent, now: {})

    def test_ap_requires_the_exact_bill_before_submitting_any_rpc(self):
        self.through_procurement()
        self.task.binding["bill_id"] += 100
        with self.assertRaisesRegex(IntegrationError, "exact bill"):
            accounts_payable.post(self.task)
        self.assertEqual([c["checkpoint"] for c in self.backend.calls], ["amend", "accept"])

    def test_ap_rejects_unpaid_draft_mismatch_without_rewriting(self):
        self.through_procurement()
        state = self.backend.states[self.task.binding["namespace"]]
        state["bill_residual"] = "100.00"
        before = copy.deepcopy(state)
        with self.assertRaisesRegex(IntegrationError, "match the bill"):
            accounts_payable.post(self.task)
        self.assertEqual(state, before)
        self.assertEqual(len(self.task.chain), 3)

    def test_denied_post_does_not_issue_d3(self):
        self.through_procurement()
        original = self.backend._reason
        self.backend._reason = lambda checkpoint, *args: "billId" if checkpoint == "post" else original(checkpoint, *args)
        self.assertFalse(accounts_payable.post(self.task))
        self.assertEqual(len(self.task.chain), 3)
        with self.assertRaisesRegex(IntegrationError, "role does not own"):
            payments.register(self.task)

    def test_rollback_and_uncertain_post_do_not_issue_d3(self):
        self.through_procurement()
        original = self.backend.perform
        self.backend.perform = lambda *args: replace(original(*args), outcome="rolled_back")
        with self.assertRaisesRegex(IntegrationError, "committed business result"):
            accounts_payable.post(self.task)
        self.assertEqual(len(self.task.chain), 3)

    def test_denial_with_uncertain_outcome_cannot_continue_negative_probe(self):
        original = self.backend.perform
        self.backend._reason = lambda *args: "priceIncreasePct"
        self.backend.perform = lambda *args: replace(original(*args), outcome="unknown")
        self.task.scenario = {**self.task.scenario, "probe_mode": "both_receivers"}
        with self.assertRaisesRegex(IntegrationError, "committed business result"):
            execute(self.task)
        self.assertEqual([c["checkpoint"] for c in self.backend.calls], ["amend"])

    def test_missing_predecessors_stop_receiving_roles(self):
        for role in (accounts_payable.post, payments.register, payments.remit):
            with self.subTest(role=role), self.assertRaises(IntegrationError):
                role(self.task)
        self.assertEqual(self.backend.calls, [])

    def test_failed_remittance_leaves_payment_committed_without_repayment(self):
        original = self.backend.perform
        def perform(checkpoint, *args):
            if checkpoint == "remit":
                raise IntegrationError("supplier unavailable; payment already committed")
            return original(checkpoint, *args)
        self.backend.perform = perform
        with self.assertRaisesRegex(IntegrationError, "payment already committed"):
            execute(self.task)
        state = self.backend.snapshot(self.task.binding)
        self.assertEqual(state["payment_count"], 1)
        self.assertEqual(state["remittance_count"], 0)
        self.assertEqual(state["bill_residual"], "0.00")
        self.assertEqual(sum(c["checkpoint"] == "pay" for c in self.backend.calls), 1)


if __name__ == "__main__":
    unittest.main()
