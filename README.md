# Agentic Procurement at Scale

This repository contains a first evolutionary prototype for enforcing a procurement action with [PortAuth](https://github.com/kyndryl-open-source/aiagent-portable-authorization). A CLI proposes a substitution to a sample purchase order, sends the signed credential and action context to PortAuth, and changes the order only when the response body explicitly says `"decision": "allow"`.

This increment intentionally does not include an LLM, Odoo integration, email parsing, a frontend, or a vendor service. The existing Odoo 19 addon scaffold remains in `custom_addons/portauth_odoo` for a later increment.

## Prerequisites

- Docker Desktop (or Podman 5+)
- Git, curl, and Python 3.10+

The demo has no third-party Python dependencies.

## 1. Start PortAuth

Clone PortAuth beside this repository and run its documented quickstart:

```bash
cd ..
git clone https://github.com/kyndryl-open-source/aiagent-portable-authorization.git
cd aiagent-portable-authorization
./quickstart.sh
```

The quickstart starts PostgreSQL, the issuer on port 3100, the engine on port 3200, and OPA. It also runs PortAuth's own smoke flow. Leave those services running, then return to this repository:

```bash
cd ../kyndryl-f26-capstone
```

## 2. Register the issuer and issue the demo credential

```bash
./scripts/setup_portauth_demo.sh
```

The setup script follows PortAuth's Compose guidance: it registers the credential issuer ID and JWKS address using the internal `portauth-issuer:3100` hostname. It then calls `/credentials/issue` to create a signed credential for `purchase_order:substitute` with a `NumericLimitConstraint` of `proposedPrice <= 100`. The credential is written to the ignored local file `.portauth/demo-credential.jwt` with mode 600.

The script's API-key defaults are PortAuth's development-only quickstart values. Override `PORTAUTH_ISSUER_KEY` and `PORTAUTH_ENGINE_KEY` if the PortAuth stack is configured differently.

## 3. Run the allow and deny demonstrations

An $80 proposal is allowed and updates the in-memory sample order:

```bash
python3 -m agents.procurement_demo "Ergonomic keyboard" 80
```

A $120 proposal receives HTTP 200 with a `deny` decision and leaves the order unchanged:

```bash
python3 -m agents.procurement_demo "Premium keyboard" 120
```

The blocked command exits with status 1 by design. An unreachable PortAuth engine, a failed credential verification, malformed JSON, or a response without an explicit allow/deny decision also fails closed and leaves the order unchanged.

## Tests

Run the dependency-free unit tests:

```bash
python3 -m unittest discover -s tests -v
```

The tests cover explicit approval, an HTTP-200 denial, an unreachable PortAuth engine, and credential verification failure. Authorization responses are mocked in unit tests; the two commands above are the live integration demonstration against the real PortAuth engine.

## Existing Odoo scaffold

The repository also contains an Odoo Community 19 development stack. It is not used by this prototype:

```bash
docker compose up -d
```

Odoo is then available at <http://localhost:8069>. Stop it with `docker compose down`.

## Assignment handoff checklist

Group repository URL: <https://github.com/Anuj-Aed/kyndryl-f26-capstone>

After the group reviews the prototype:

1. Commit and push the working code to the group GitHub repository.
2. Create and push the tag `software-prototype` on the submitted commit.
3. Create `GroupName_SoftwarePrototype.pdf` containing the group repository URL.
4. Confirm with the instructor whether the Teams destination is **Project Documentation** or **Project Management**, because the assignment wording is inconsistent.
5. Upload the PDF to the confirmed Teams folder before the Canvas deadline.

No tag or push is performed by the prototype setup.
