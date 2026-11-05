import io
import json
import unittest
from datetime import datetime, timezone
from urllib.error import HTTPError

from portauth_chain.credential_admin import (
    CredentialAdminError, introspect_credential, issue_credential, revoke_credential,
)


class Response(io.BytesIO):
    def __init__(self, status, value):
        super().__init__(json.dumps(value).encode())
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class CredentialAdminTests(unittest.TestCase):
    def test_issue_sends_bearer_and_exact_lifecycle_fields(self):
        seen = {}

        def opener(request, timeout):
            seen.update(url=request.full_url, headers=dict(request.headers),
                        body=json.loads(request.data), timeout=timeout)
            return Response(201, {"credentialId": "urn:uuid:1", "credential": "a.b.c",
                                  "issuerId": "issuer", "validFrom": "2026-11-03T00:00:00Z",
                                  "validUntil": "2026-11-04T00:00:00Z"})

        result = issue_credential("http://issuer:3100", "secret", agent_id="agent:one",
                                  audience="engine", permissions=["purchase_order:write_line"],
                                  constraints=[], valid_until=datetime(2026, 11, 4, tzinfo=timezone.utc),
                                  opener=opener)
        self.assertEqual(result["credentialId"], "urn:uuid:1")
        self.assertEqual(seen["url"], "http://issuer:3100/credentials/issue")
        self.assertEqual(seen["headers"]["Authorization"], "Bearer secret")
        self.assertEqual(seen["body"], {"agentId": "agent:one", "audience": "engine",
                                        "permissions": ["purchase_order:write_line"], "constraints": [],
                                        "validUntil": "2026-11-04T00:00:00Z"})

    def test_revoke_and_introspect_validate_confirmations(self):
        replies = iter([Response(200, {"credentialId": "id-1", "revoked": True}),
                        Response(200, {"active": False, "revoked": True})])
        opener = lambda *_args, **_kwargs: next(replies)
        self.assertTrue(revoke_credential("http://issuer:3100", "secret", "id-1", "finished", opener)["revoked"])
        self.assertFalse(introspect_credential("http://issuer:3100", "id-1", opener)["active"])

    def test_failures_are_bounded_and_do_not_echo_secrets(self):
        def refused(request, timeout):
            raise HTTPError(request.full_url, 401, "no", {}, io.BytesIO(b'{"error":"unauthorized"}'))

        with self.assertRaises(CredentialAdminError) as raised:
            issue_credential("http://issuer:3100", "top-secret", agent_id="agent", audience="engine",
                             permissions=["x:y"], constraints=[],
                             valid_until=datetime(2026, 11, 4, tzinfo=timezone.utc), opener=refused)
        self.assertNotIn("top-secret", str(raised.exception))
        with self.assertRaises(CredentialAdminError):
            introspect_credential("file:///tmp/issuer", "id", lambda *_args, **_kwargs: None)


if __name__ == "__main__":
    unittest.main()
