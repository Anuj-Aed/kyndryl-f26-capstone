# Full Environment Setup

The repository's full local environment is a six-service Docker Compose stack. The provided setup scripts use Docker Compose v2.

| Service | Purpose | Local endpoint |
|---|---|---|
| `odoo-db` | Odoo PostgreSQL database | internal only |
| `odoo` | Odoo Community 19 and the seeded addon | `http://localhost:8069` |
| `portauth-db` | PortAuth PostgreSQL database | internal only |
| `portauth-issuer` | Signs authorization credentials | `http://localhost:3100` |
| `portauth-engine` | Verifies credentials and evaluates requests | `http://localhost:3200` |
| `opa` | PortAuth's advisory policy sidecar | `http://localhost:8181` |

## Reproducibility

The PortAuth source is fetched at commit `53328ce3a28e958316da378c9d97dbccdb974234`. The setup script rejects a different or dirty checkout. The issuer and engine Docker builds verify the exact source file list and SHA-256 values in `docker/portauth/source.sha256` before copying source into the runtime image.

Odoo, PostgreSQL, OPA, and Node references use immutable digests in `docker-compose.yml`. OPA is intentionally pinned to `linux/amd64`; ARM hosts may use Docker Desktop emulation.

## Setup lifecycle

`scripts/setup_environment.sh` is safe to rerun. It retains named volumes, installs or upgrades `portauth_odoo` in `portauth_test`, and issues a new credential. The addon seed data uses stable XML IDs and normal upgrade semantics so edited or deleted demo records are restored to the canonical scenario without duplicates. The setup trap attempts to restart Odoo if module maintenance fails.

`scripts/smoke_test_environment.sh` is the acceptance check for this environment. It checks service/container health, OPA policy evaluation, Odoo seed invariants, repository unit tests, and the live PortAuth allow/deny paths.

## Scope boundary

Odoo contains real seeded vendor, product, supplier-price, purchase-order, and purchase-order-line records. The current authorization call is still demonstrated by `agents/procurement_demo.py`, which changes an in-memory order after PortAuth approval. Connecting Odoo's purchase-order substitution operation to PortAuth is intentionally deferred to the next increment.
