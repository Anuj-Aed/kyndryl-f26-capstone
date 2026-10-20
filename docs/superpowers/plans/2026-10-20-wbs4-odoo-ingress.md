# WBS 4 — Odoo Ingress Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Odoo 19 read `X-PortAuth-Chain` and `Idempotency-Key` on every JSON-2 call, refuse agent-user writes that lack valid headers with `AccessError`, hand the parsed headers to protected methods through one helper, and leave human users untouched.

**Architecture:** A controller subclass in `portauth_odoo` re-exposes Odoo's `/json/2/<model>/<method>` endpoint and calls `ingress.capture()` before the parent. `capture` parses the headers for agent users on non-readonly methods, raises `AccessError` on any fault, and stores the result on the `request` object (the env context is replaced by the endpoint, so it cannot carry them). Protected methods read it back with `ingress.current()`. Pure parsing lives in Odoo-free code so it runs in the repo's Docker-free test suite; everything HTTP-facing is proved with Odoo `HttpCase` tests inside the container.

**Tech Stack:** Odoo 19 Community (`odoo:19.0@sha256:dd9013e6…`, build `19.0-20260926`), its auto-installed `rpc` addon, Python 3.10+ `unittest`, Docker Compose v2, bash scripts in `scripts/`.

**Spec:** `docs/superpowers/specs/2026-10-20-wbs4-odoo-ingress-design.md`

## Global Constraints

- Chain header: `X-PortAuth-Chain`, base64url without padding of a JSON array of strings, raw text at most **32768 bytes**. Codec is a byte-identical copy of `portauth_chain/header.py`.
- Key header: `Idempotency-Key`, **1–128** printable ASCII characters, no whitespace (regex `^[\x21-\x7e]{1,128}$`).
- Agent group XML ID: `portauth_odoo.group_portauth_agent`. Agent test is `request.env.user.has_group(...)`; no superuser exception is needed because `has_group` is plain membership.
- Enforcement: agent user + method not marked `@api.readonly` → both headers required and valid. Readonly methods and human users are never parsed.
- Every ingress refusal is `odoo.exceptions.AccessError` (HTTP 403 via the JSON-2 dispatcher) with a message starting `PortAuth ingress:` that names the header and the fault, never the value.
- Ingress never calls the PortAuth engine.
- Headers travel on `request.portauth_headers`, never in the env context.
- No new Python dependencies. The repo-root suite (`python -m unittest discover -s tests`) stays Docker-free and green (77 tests today).
- Files are LF (`.gitattributes` pins it). Shell scripts are bash, run from Git Bash or WSL; on this machine `docker` needs `C:\Program Files\Docker\Docker\resources\bin` on PATH and `python3` needs the Store alias disabled or a shim.
- Odoo tests: `@tagged("post_install", "-at_install")`, run with `--test-tags /portauth_odoo` on a throwaway copy of `portauth_test`.

## Review Focus

1. Chain header present but empty (`X-PortAuth-Chain: `) → treated as missing, not as an empty array. Test in Task 1.
2. Chain decodes to `[]` → refused with `X-PortAuth-Chain is empty` (a reason the spec did not list; added here because an empty chain can never authorize anything). Test in Task 1.
3. Header names arrive in any case (`x-portauth-chain`) → parsed the same. Test in Task 1.
4. Agent calls a model or method that does not exist, with no headers → Odoo's 404, not our 403. Test in Task 3.
5. Agent sends garbage headers on a readonly method → 200; readonly calls are never parsed. Test in Task 3.

---

## File Structure

| File | Responsibility |
| --- | --- |
| `custom_addons/portauth_odoo/chain_header.py` | byte-identical copy of `portauth_chain/header.py` |
| `custom_addons/portauth_odoo/ingress.py` | constants, `PortAuthHeaders`, `IngressError`, `parse_headers` (Odoo-free); `is_agent`, `is_readonly`, `capture`, `current` (import Odoo inside the function) |
| `custom_addons/portauth_odoo/controllers/__init__.py`, `controllers/json2.py` | `PortAuthJson2Controller` |
| `custom_addons/portauth_odoo/security/portauth_security.xml` | `group_portauth_agent` |
| `custom_addons/portauth_odoo/__manifest__.py`, `__init__.py` | depends on `rpc`, loads security, imports controllers, version `19.0.1.1.0` |
| `custom_addons/portauth_odoo/tests/__init__.py`, `tests/common.py` | `IngressCase(HttpCase)`: users, API keys, `call()` |
| `custom_addons/portauth_odoo/tests/test_ingress.py` | W4.2, W4.3, W4.4 tests |
| `tests/test_ingress_parse.py` | Docker-free tests of `parse_headers` and the codec copy |
| `scripts/test_odoo_module.sh` | runs the Odoo suite on `portauth_test_ci` |
| `scripts/smoke_test_environment.sh` | calls the script above |
| `docs/odoo-json2-hook.md` | W4.1 note |
| `custom_addons/portauth_odoo/README.md`, `README.md` | what the module enforces; progress check |

---

### Task 1: Header parsing, Odoo-free (W4.2 groundwork, W4.3 rules)

**Files:**
- Create: `custom_addons/portauth_odoo/chain_header.py`, `custom_addons/portauth_odoo/ingress.py`
- Test: `tests/test_ingress_parse.py`

**Interfaces:**
- Consumes: `portauth_chain.header.encode_chain` (tests only, to build valid headers).
- Produces, in `ingress.py`:
  - `CHAIN_HEADER = "X-PortAuth-Chain"`, `KEY_HEADER = "Idempotency-Key"`, `MAX_HEADER_BYTES = 32 * 1024`, `MAX_KEY_LENGTH = 128`, `AGENT_GROUP = "portauth_odoo.group_portauth_agent"`
  - `@dataclass(frozen=True) class PortAuthHeaders: chain: tuple[str, ...]; raw_chain: str; idempotency_key: str`
  - `class IngressError(ValueError)`
  - `parse_headers(headers: Mapping[str, str]) -> PortAuthHeaders` — header lookup is case-insensitive over `headers.items()`; checks in this order and raises `IngressError` with exactly this text: `X-PortAuth-Chain missing` (absent or empty), `X-PortAuth-Chain exceeds 32768 bytes`, `Idempotency-Key missing`, `Idempotency-Key invalid`, `X-PortAuth-Chain is not base64url`, `X-PortAuth-Chain is not a JSON array of strings`, `X-PortAuth-Chain is empty`.
  - `chain_header.py` exports `MAX_CHAIN_HEADER_BYTES`, `encode_chain`, `decode_chain` (unchanged copy). `ingress.py` imports it as `try: from . import chain_header / except ImportError: import chain_header` so the file works both as `odoo.addons.portauth_odoo.ingress` and as a top-level module on `sys.path`.

- [ ] **Step 1: Copy the codec.** `cp portauth_chain/header.py custom_addons/portauth_odoo/chain_header.py`. No edits.

- [ ] **Step 2: Write the failing tests** in `tests/test_ingress_parse.py`. Put `custom_addons/portauth_odoo` first on `sys.path` at module top, then `import ingress`. Helper `valid_chain_header(n_bytes: int | None = None) -> str`: with `n_bytes=None` returns `encode_chain(["a.b.c", "d.e.f", "g.h.i", "j.k.l"])`; with `n_bytes` returns `encode_chain(["a" * (n_bytes * 3 // 4 - 4)])`, which is exactly `n_bytes` characters when `n_bytes` is a multiple of 4. Helper `headers(chain, key="k-1") -> dict`.

```python
def test_valid_chain_round_trips_in_order(self):
    parsed = ingress.parse_headers(headers(valid_chain_header()))
    self.assertEqual(parsed.chain, ("a.b.c", "d.e.f", "g.h.i", "j.k.l"))
    self.assertEqual(parsed.raw_chain, valid_chain_header())
    self.assertEqual(parsed.idempotency_key, "k-1")

def test_header_names_are_case_insensitive(self):
    lower = {"x-portauth-chain": valid_chain_header(), "idempotency-key": "k-1"}
    self.assertEqual(ingress.parse_headers(lower).idempotency_key, "k-1")

def test_missing_chain(self):           # {} and {"X-PortAuth-Chain": ""} both → "X-PortAuth-Chain missing"
def test_chain_at_limit_passes(self):   # valid_chain_header(32768) parses; len == 32768
def test_chain_over_limit_fails(self):  # valid_chain_header(32768) + "A" → "X-PortAuth-Chain exceeds 32768 bytes"
def test_missing_key(self):             # headers(valid, key=None) → "Idempotency-Key missing"
def test_key_too_long_or_with_space(self):  # "k" * 129 and "k 1" → "Idempotency-Key invalid" (subTest each)
def test_chain_not_base64url(self):     # "not*base64url" → "X-PortAuth-Chain is not base64url"
def test_chain_not_array_of_strings(self):  # base64url of '{"a":1}' and of '[1,2]' → "X-PortAuth-Chain is not a JSON array of strings"
def test_empty_array_is_rejected(self): # encode_chain([]) → "X-PortAuth-Chain is empty"
def test_messages_never_echo_values(self):  # for every failing case above: assertNotIn(header value, str(err))
def test_codec_copy_is_identical(self): # Path("custom_addons/portauth_odoo/chain_header.py").read_bytes() == Path("portauth_chain/header.py").read_bytes()
```

Size check precedes the base64url check, so the over-limit case must report `exceeds`, not `not base64url`.

- [ ] **Step 3: Run** `.venv/Scripts/python -m unittest tests.test_ingress_parse -v` → FAIL (`ModuleNotFoundError: ingress`).

- [ ] **Step 4: Implement** the Odoo-free part of `ingress.py`: constants, dataclass, `IngressError`, `_get(headers, name)` (case-insensitive), `parse_headers`. Leave `is_agent`, `is_readonly`, `capture`, `current` for Task 3.

- [ ] **Step 5: Run** the same command → PASS. Then `.venv/Scripts/python -m unittest discover -s tests` → 77 + new tests, all OK.

- [ ] **Step 6: Commit** `feat(ingress): parse X-PortAuth-Chain and Idempotency-Key (W4.2)`.

### Task 2: Module wiring and the Odoo test harness (W4.4)

**Files:**
- Modify: `custom_addons/portauth_odoo/__manifest__.py`, `custom_addons/portauth_odoo/__init__.py`
- Create: `custom_addons/portauth_odoo/security/portauth_security.xml`, `custom_addons/portauth_odoo/tests/__init__.py`, `custom_addons/portauth_odoo/tests/common.py`, `custom_addons/portauth_odoo/tests/test_ingress.py`, `scripts/test_odoo_module.sh`

**Interfaces:**
- Produces:
  - `res.groups` record `group_portauth_agent`, name `PortAuth agent`, `implied_ids` = `base.group_user`.
  - `tests/common.py`: `@tagged("post_install", "-at_install") class IngressCase(HttpCase)` with class attributes set in `setUpClass`: `line` (`env.ref("portauth_odoo.purchase_order_line_standard_keyboard")`), `agent`, `human` (users with login `portauth-agent` / `portauth-human`, password `portauth-test`, groups `base.group_user` + `purchase.group_purchase_user`, agent also in `portauth_odoo.group_portauth_agent`), `agent_key`, `human_key` (from `env["res.users.apikeys"].with_user(user).sudo()._generate(None, "ingress test", None)`).
  - `IngressCase.call(self, api_key: str, model: str, method: str, body: dict, chain: str | None = None, key: str | None = None) -> requests.Response`: `self.url_open(f"/json/2/{model}/{method}", json=body, headers=...)` with `Authorization: bearer <api_key>`, `X-Odoo-Database: <self.env.cr.dbname>`, `Content-Type: application/json`, plus `X-PortAuth-Chain` and `Idempotency-Key` when given.
  - `IngressCase.valid_chain() -> str`: `encode_chain` of four placeholder JWT strings using `odoo.addons.portauth_odoo.chain_header`.
  - `IngressCase.write_body(price: float) -> dict`: `{"ids": [self.line.id], "vals": {"price_unit": price}}`.
  - `scripts/test_odoo_module.sh`: stops `odoo`, `dropdb --if-exists portauth_test_ci`, `createdb -T portauth_test portauth_test_ci` (both via `docker compose exec -T odoo-db … -U odoo`), runs `docker compose run --rm --no-deps odoo odoo --database=portauth_test_ci --update=portauth_odoo --test-enable --test-tags=/portauth_odoo --stop-after-init`, and in an EXIT trap drops the copy and `docker compose up -d odoo`. Exit status is Odoo's. Prints the `odoo.tests.result` summary line.

- [ ] **Step 1: Write the failing tests** in `tests/test_ingress.py` (W4.4 first, because they pass with no override and prove the harness):

```python
def test_human_write_without_headers_succeeds(self):
    response = self.call(self.human_key, "purchase.order.line", "write", self.write_body(51.0))
    self.assertEqual(response.status_code, 200, response.text)
    self.line.invalidate_recordset()
    self.assertEqual(self.line.price_unit, 51.0)

def test_human_write_with_chain_is_ignored(self):
    response = self.call(self.human_key, "purchase.order.line", "write", self.write_body(52.0),
                         chain=self.valid_chain(), key="k-1")
    self.assertEqual(response.status_code, 200, response.text)
```

- [ ] **Step 2: Wire the module.** Manifest: `"depends": ["purchase", "account", "rpc"]`, `"data": ["security/portauth_security.xml", "data/procurement_scenario_data.xml"]`, `"version": "19.0.1.1.0"`. `__init__.py`: `from . import models` stays; add nothing else yet (controllers come in Task 3). Write the group XML. `tests/__init__.py`: `from . import test_ingress`.

- [ ] **Step 3: Write `scripts/test_odoo_module.sh`** as specified; `chmod +x`.

- [ ] **Step 4: Run** `./scripts/test_odoo_module.sh` → module upgrades, 2 tests, `0 failed, 0 error(s)`, exit 0. If `createdb` fails with "being accessed by other users", the stop of `odoo` did not finish; the script must `docker compose stop odoo` and wait for `docker compose ps -q odoo` to report no running container before copying.

- [ ] **Step 5: Commit** `feat(portauth_odoo): agent group, rpc dependency, HttpCase harness (W4.4)`.

### Task 3: Controller override and rejection (W4.3)

**Files:**
- Create: `custom_addons/portauth_odoo/controllers/__init__.py`, `custom_addons/portauth_odoo/controllers/json2.py`
- Modify: `custom_addons/portauth_odoo/__init__.py`, `custom_addons/portauth_odoo/ingress.py`, `custom_addons/portauth_odoo/tests/test_ingress.py`

**Interfaces:**
- Consumes: `parse_headers`, `IngressError`, `AGENT_GROUP` from Task 1; `IngressCase` from Task 2.
- Produces, in `ingress.py` (each imports Odoo inside the function body so the module stays importable without Odoo):
  - `is_agent(user) -> bool` — `user.has_group(AGENT_GROUP)`.
  - `is_readonly(registry, model_name: str, method_name: str) -> bool` — `True` when `model_name not in registry`; else walk `registry[model_name].mro()` and return the first `_readonly` attribute found on `getattr(cls, method_name, None)`; `False` if none.
  - `capture(model_name: str, method_name: str) -> None` — returns early unless agent and not readonly; `parse_headers(request.httprequest.headers)`; `IngressError` → `raise AccessError(f"PortAuth ingress: {exc}") from exc`; success → `request.portauth_headers = parsed`.
  - `controllers/json2.py`: `class PortAuthJson2Controller(WebJson2Controller)` (import from `odoo.addons.rpc.controllers.json2`) with `@http.route()` (no arguments) `def web_json_2_rpc(self, __model__, __method__, **kwargs)`: `ingress.capture(__model__, __method__)` then `return super().web_json_2_rpc(__model__, __method__, **kwargs)`.

- [ ] **Step 1: Write the failing tests** in `test_ingress.py`. Helper `assert_refused(self, response, fragment: str)`: status 403, `body["name"] == "odoo.exceptions.AccessError"`, `body["message"].startswith("PortAuth ingress: ")`, `fragment in body["message"]`, and `self.line.price_unit` still `50.0` after `invalidate_recordset()`.

```python
def test_agent_write_missing_chain_is_refused(self):      # key only → "X-PortAuth-Chain missing"
def test_agent_write_missing_key_is_refused(self):        # chain only → "Idempotency-Key missing"
def test_agent_write_non_base64url_chain_is_refused(self):  # chain="not*base64url", key → "not base64url"
def test_agent_write_oversized_chain_is_refused(self):    # 32769-byte chain → "exceeds 32768 bytes"
def test_agent_read_without_headers_passes(self):
    body = {"domain": [["id", "=", self.line.id]], "fields": ["price_unit"]}
    response = self.call(self.agent_key, "purchase.order.line", "search_read", body)
    self.assertEqual(response.status_code, 200, response.text)
    self.assertEqual(response.json()[0]["price_unit"], 50.0)
def test_agent_read_with_garbage_headers_passes(self):   # same, chain="not*base64url", key="k 1" → 200
def test_agent_unknown_model_is_404_not_403(self):       # "no.such.model", "write", no headers → 404
def test_agent_write_with_valid_headers_reaches_odoo(self):  # valid chain + key → 200, price_unit 53.0 persisted
def test_admin_is_not_an_agent(self):                    # key for env.ref("base.user_admin"), write, no headers → 200
```

The oversized chain is built with the same arithmetic as Task 1: `encode_chain(["a" * (32768 * 3 // 4 - 4)]) + "A"`.

- [ ] **Step 2: Run** `./scripts/test_odoo_module.sh` → the four refusal tests FAIL with status 200 (no override yet); `test_agent_unknown_model` and the read tests already pass.

- [ ] **Step 3: Implement** `is_agent`, `is_readonly`, `capture` in `ingress.py`; write `controllers/__init__.py` (`from . import json2`) and `controllers/json2.py`; add `from . import controllers` to the module `__init__.py`.

- [ ] **Step 4: Run** `./scripts/test_odoo_module.sh` → all tests pass, exit 0. Also run `.venv/Scripts/python -m unittest tests.test_ingress_parse` → still PASS (proves `ingress.py` imports without Odoo).

- [ ] **Step 5: Commit** `feat(portauth_odoo): refuse agent writes without valid PortAuth headers (W4.3)`.

### Task 4: Reading the headers inside the protected methods (W4.2)

**Files:**
- Modify: `custom_addons/portauth_odoo/ingress.py`, `custom_addons/portauth_odoo/tests/test_ingress.py`

**Interfaces:**
- Produces: `current() -> PortAuthHeaders | None` — `getattr(request, "portauth_headers", None)` when `odoo.http.request` is truthy, else `None`. This is the call W6.1–W6.3 will make.

- [ ] **Step 1: Write the failing test.** One test, three subTests, one per protected method. For each `(model, method, body)` in `[("purchase.order.line", "write", self.write_body(54.0)), ("account.move", "action_post", {"ids": []}), ("account.payment.register", "action_create_payments", {"ids": []})]`: patch the method on `self.registry[model]` with a recorder `def recorder(records, *args, **kwargs): seen.append(ingress.current()); return True` using `self.patch(...)`; call with the agent key, `chain=self.valid_chain()`, `key="k-42"`; assert 200, `len(seen) == 1`, `seen[0].chain == tuple(json.loads(base64url-decode of valid_chain()))`, `seen[0].raw_chain == self.valid_chain()`, `seen[0].idempotency_key == "k-42"`.

Empty `ids` on the bill and payment methods is deliberate: no bill or journal is seeded yet (W1.4), and the recorder returns before the real method would call `ensure_one()`.

- [ ] **Step 2: Run** `./scripts/test_odoo_module.sh` → FAIL (`AttributeError: module has no attribute 'current'`).

- [ ] **Step 3: Implement** `current()`.

- [ ] **Step 4: Run** → PASS.

- [ ] **Step 5: Add a second test** `test_current_is_none_outside_a_request`: in the test body itself (no HTTP call) `self.assertIsNone(ingress.current())`. Run → PASS without code change (it documents the cron/shell behaviour W5.1 relies on).

- [ ] **Step 6: Commit** `feat(portauth_odoo): ingress.current() hands headers to protected methods (W4.2)`.

### Task 5: Other routes, smoke hook, and the W4.1 note

**Files:**
- Modify: `custom_addons/portauth_odoo/tests/test_ingress.py`, `scripts/smoke_test_environment.sh`, `custom_addons/portauth_odoo/README.md`, `README.md`
- Create: `docs/odoo-json2-hook.md`

- [ ] **Step 1: Write the test** `test_web_client_route_is_untouched`: `self.authenticate("portauth-human", "portauth-test")`, then `self.url_open("/web/dataset/call_kw/purchase.order.line/write", json={"jsonrpc": "2.0", "method": "call", "params": {"model": "purchase.order.line", "method": "write", "args": [[self.line.id], {"price_unit": 55.0}], "kwargs": {}}})` → 200 and `response.json()["result"] is True`. Run `./scripts/test_odoo_module.sh` → PASS without code change (the override is bound to the JSON-2 route only).

- [ ] **Step 2: Hook the smoke test.** In `scripts/smoke_test_environment.sh`, after the `echo "PASS: Python unit tests passed."` line, add `./scripts/test_odoo_module.sh` and `echo "PASS: portauth_odoo Odoo tests passed."`. Run `./scripts/smoke_test_environment.sh` → ends with `PASS: full environment smoke test completed successfully.`

- [ ] **Step 3: Write `docs/odoo-json2-hook.md`** (the W4.1 deliverable) with these sections, in this order: image digest and build (`19.0-20260926`); file and class (`addons/rpc/controllers/json2.py`, `WebJson2Controller.web_json_2_rpc`, route decorator quoted, line 49; `with_context` call line 66; `_web_json_2_rpc_readonly` line 23); the call path diagram from the spec; the trap (env context replaced; headers ride on `request`); the header read inside a protected method, quoting the six-line pattern `headers = ingress.current()` / `if headers is None: raise AccessError(...)` as W6 will write it; the fallback hook `ir.http._pre_dispatch` with the `routing['type'] == 'json2'` filter; what ingress does and does not check (shape only, no engine call).

- [ ] **Step 4: Update READMEs.** Module README: three short paragraphs: what the group means, what an agent must send, what happens on failure, and the one-line command to run the tests. Root README "Progress Check": move WBS 4 from "Not done" to "Done" with the four card IDs, and note `scripts/test_odoo_module.sh`.

- [ ] **Step 5: Run everything once more:** `.venv/Scripts/python -m unittest discover -s tests` → OK; `./scripts/smoke_test_environment.sh` → PASS.

- [ ] **Step 6: Commit** `docs: W4.1 JSON-2 hook note; wire Odoo tests into the smoke test`.

---

## Self-review notes

- Spec coverage: components table → Tasks 1–5; decisions 1–4 → Task 3; decision 5 already committed; test table → Tasks 2–5 (every row has a named test); out-of-scope list untouched.
- Names used across tasks: `parse_headers`, `IngressError`, `PortAuthHeaders(chain, raw_chain, idempotency_key)`, `AGENT_GROUP`, `is_agent`, `is_readonly`, `capture`, `current`, `IngressCase.call/valid_chain/write_body`, `scripts/test_odoo_module.sh`. Checked consistent.
- Added beyond the spec: the `X-PortAuth-Chain is empty` reason (Review Focus 2) and case-insensitive lookup (Review Focus 3). Both are tightenings; neither changes an interface.
