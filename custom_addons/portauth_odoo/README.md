# PortAuth Odoo

An Odoo addon that checks delegated PortAuth credentials before selected AI-agent
operations. The addon is installed in Odoo; PortAuth issuer and verifier
services run separately and must be reachable from the Odoo server.

## Requirements

- Odoo 19.0 for this project build.
- The Python packages `PyJWT[crypto]` and `cryptography`.
- A configured PortAuth issuer and verifier, with public signing keys
  registered at the verifier.
- An API credential chain sent in `X-PortAuth-Chain` and an
  `Idempotency-Key` on protected agent requests.

Configure `PORTAUTH_ENGINE_URL` and `PORTAUTH_ISSUER_URL` for the Odoo server.
The module defaults to the service names used by the local Docker Compose
deployment. Keep issuer signing keys outside Odoo and outside the repository.

## Protected operations

Agent users are assigned to the **PortAuth Agent** group and linked to a
PortAuth principal by an administrator. Human users keep the ordinary Odoo
workflow. Agent writes to purchase-order lines, vendor-bill posting, and vendor
payment registration are checked against the verifier before the business
operation runs. Unsupported financial write paths are refused for agents.
Other model writes remain governed by Odoo access rights and are not a general
PortAuth boundary.

The purchase-order guard supports one existing line on a draft RFQ. Product
substitution requires the exact Odoo product ID to be bound in the delegated
credential. Bill and payment checks derive the product binding from the
purchase line connected to the bill.

## Standalone packaging

The `portauth_chain` Python helpers used by the addon are included in this
module, so an Odoo installation does not need the capstone repository on its
Python path. The helper package is namespaced under this addon; keep changes to
the shared capstone implementation synchronized when updating the packaged
copy.

The root capstone repository contains Docker Compose deployment examples,
issuer configuration, and live acceptance scripts. Those project-specific
files are not required to install the addon itself.
