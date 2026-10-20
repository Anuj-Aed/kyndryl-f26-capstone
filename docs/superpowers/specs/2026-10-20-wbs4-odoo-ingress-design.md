# WBS 4 — Odoo ingress: design

Date: 2026-10-20. Cards: W4.1 Find the JSON-2 hook, W4.2 Capture headers, W4.3 Reject bad headers, W4.4 Human-user regression. Source of the cards: `docs/task-cards.md`.

## Goal

Make Odoo read two request headers on every JSON-2 call and hand them to the protected methods that later WBS cards guard:

- `X-PortAuth-Chain`: base64url (no padding) of a JSON array of JWT strings, at most 32 KiB. Codec in `portauth_chain/header.py`.
- `Idempotency-Key`: an opaque string the agent chooses per attempt.

An agent user that writes without valid headers is refused with `AccessError`. A human user is never affected.

## What we found on Odoo 19 (W4.1)

Read from the `19.0` branch on GitHub on 2026-10-20, then checked against the pinned image (`odoo:19.0@sha256:dd9013e6...`, Odoo build `19.0-20260926`). The image's `/usr/lib/python3/dist-packages/odoo/addons/rpc/controllers/json2.py` is byte-identical to the branch copy. In the image, the route decorator starts at line 49, `web_json_2_rpc` at line 57, the `with_context` call is line 66, and `_web_json_2_rpc_readonly` starts at line 23.

**The route.** Odoo 19 moved the RPC endpoints out of `base` into an auto-installed addon named `rpc` (`addons/rpc`, in the default `--load` list `base,rpc,web`). The JSON-2 endpoint is `WebJson2Controller.web_json_2_rpc` in `addons/rpc/controllers/json2.py`:

```python
@http.route(
    '/json/2/<__model__>/<__method__>',
    methods=['POST'],
    auth='bearer',
    type='json2',
    readonly=_web_json_2_rpc_readonly,
    save_session=False,
)
def web_json_2_rpc(self, __model__, __method__, ids=(), context=frozendict(), **kwargs):
    Model = request.env[__model__].with_context(context)
    func = get_public_method(Model, __method__)
    ...
    return func(Model.browse(ids), **kwargs)
```

`_web_json_2_rpc_readonly` walks the model's MRO and returns the method's `_readonly` attribute (set by `@api.readonly`), else `False`.

**The call path for one request:**

```
Request._serve_db
  → ir.http._match                       find the rule
  → ir.http._authenticate                auth='bearer' → _auth_method_bearer:
                                         res.users.apikeys._check_credentials → request.update_env(user=uid)
  → ir.http._pre_dispatch(rule, args)    extension point; args = {'__model__', '__method__'}
  → Json2Dispatcher.dispatch             JSON body → request.params
  → ir.http._dispatch → endpoint         web_json_2_rpc → the model method
```

Headers are reachable everywhere on this path as `request.httprequest.headers`. The database comes from `X-Odoo-Database` in `Request._get_session_and_dbname`.

**Trap: the env context is replaced.** `web_json_2_rpc` calls `with_context(context)` with the body's `context`, default empty. A positional dict replaces the whole context. Anything a pre-dispatch hook puts into `request.env.context` is dropped before the method runs. The headers therefore ride on the `request` object, not the context. `odoo.http.Request` defines no `__slots__`, so an attribute can be set on it.

**Retries.** `Request._serve_db` wraps the whole serve in `odoo.service.model.retrying`. On a serialization failure it reruns authentication, pre-dispatch and the controller. The hook must be deterministic and must not write anywhere.

**Errors.** `Json2Dispatcher.handle_error` turns a `UserError` subclass into HTTP `exc.http_status` with a JSON body from `serialize_exception`: `name`, `message`, `arguments`, `context`, `debug`. `AccessError` gives 403.

**Primary hook:** override `web_json_2_rpc` in a controller subclass. **Fallback hook:** override `ir.http._pre_dispatch` and filter on `rule.endpoint.routing['type'] == 'json2'`. Both see model and method and both run before the body is parsed.

## Decisions

1. **Enforce on every non-readonly JSON-2 call by an agent user.** A method Odoo marks `@api.readonly` passes with no headers, so agents can `search_read` bills and journals. Any other method needs both headers, valid, or the call is refused at ingress. This closes the side door of calling `purchase.order.write` instead of the protected method. Agent write access outside the protected models is an access-rights question for W1.4 and W6.4, not for ingress.
2. **Controller override is primary.** It runs only for `/json/2/` and has the model and method in hand. `ir.http._pre_dispatch` is documented as the fallback.
3. **Headers travel on `request`, never in the env context** (see the trap above).
4. **Ingress checks shape only.** No call to the PortAuth engine. The verifier call and the decision ID are W5.1.
5. **Un-ignore `docs/`.** The `.gitignore` line `docs/` goes; `docs/task-cards.md` and `docs/*.pdf` stay ignored. This spec and the W4.1 note are committed.

## Components

All new code is in `custom_addons/portauth_odoo`. `portauth_chain` and `agents` do not change.

| File | Responsibility |
| --- | --- |
| `__manifest__.py` | add `rpc` to `depends`; add the security file; version `19.0.1.1.0` |
| `__init__.py` | import `controllers` |
| `chain_header.py` | byte-identical copy of `portauth_chain/header.py`. The Odoo container cannot import the repo's packages. A repo test asserts the two files are identical. |
| `ingress.py` | header parsing, agent and readonly checks, storage on `request`, the `current()` reader. No ORM model. |
| `controllers/__init__.py`, `controllers/json2.py` | `PortAuthJson2Controller(WebJson2Controller)`: re-exposes `web_json_2_rpc` with a bare `@http.route()`, calls `ingress.capture(__model__, __method__)`, then `super()` |
| `security/portauth_security.xml` | `group_portauth_agent` (`res.groups`, implies `base.group_user`) |
| `tests/__init__.py`, `tests/test_ingress.py` | `HttpCase` tests, section Testing |
| `docs/odoo-json2-hook.md` | the W4.1 note: file, class, route, call path, the trap, a header read inside a protected method, the fallback, image digest and line numbers |
| `tests/test_ingress_parse.py` (repo root) | Docker-free tests of `parse_headers` and the codec copy |
| `scripts/test_odoo_module.sh` | runs the Odoo suite on a throwaway copy of `portauth_test` |
| `scripts/smoke_test_environment.sh` | one added line calling the script above |
| `.gitignore` | decision 5 |

## Interfaces (`ingress.py`)

```python
CHAIN_HEADER = "X-PortAuth-Chain"
KEY_HEADER = "Idempotency-Key"
MAX_HEADER_BYTES = 32 * 1024          # applies to each header's raw text
MAX_KEY_LENGTH = 128                  # printable ASCII, no whitespace
AGENT_GROUP = "portauth_odoo.group_portauth_agent"

@dataclass(frozen=True)
class PortAuthHeaders:
    chain: tuple[str, ...]            # decoded JWT strings, in order
    raw_chain: str                    # header text as received, for W5.1 to hash
    idempotency_key: str

class IngressError(ValueError):
    """Reason text names the header and the fault; never the value."""

def parse_headers(headers: Mapping[str, str]) -> PortAuthHeaders
def is_agent(user) -> bool
def is_readonly(registry, model_name: str, method_name: str) -> bool
def capture(model_name: str, method_name: str) -> None
def current() -> PortAuthHeaders | None
```

- `parse_headers` checks, in order: chain present; chain raw length ≤ 32768 bytes; key present; key length ≤ 128 and printable ASCII without whitespace; chain is base64url (`[A-Za-z0-9_-]*`); chain decodes to a JSON array of strings. Each failure raises `IngressError` with one of: `X-PortAuth-Chain missing`, `X-PortAuth-Chain exceeds 32768 bytes`, `Idempotency-Key missing`, `Idempotency-Key invalid`, `X-PortAuth-Chain is not base64url`, `X-PortAuth-Chain is not a JSON array of strings`. Decoding uses `chain_header.decode_chain`.
- `is_readonly` mirrors `_web_json_2_rpc_readonly`: walk `registry[model_name].mro()`, return the first `_readonly` found, else `False`. Unknown model → `True` (the parent raises `NotFound`; nothing to guard).
- `capture`: `if not is_agent(request.env.user) or is_readonly(...): return`. Else `parse_headers(request.httprequest.headers)`; on `IngressError` raise `AccessError(f"PortAuth ingress: {reason}")`; on success `request.portauth_headers = result`.
- `current`: `getattr(odoo.http.request, "portauth_headers", None)` when there is a request, else `None`. A protected method calls this. W5.1 treats `None` as deny for an agent user and as "no chain" for a human.

## Data flow

```
agent → POST /json/2/purchase.order.line/write
        Authorization: bearer <api key>
        X-Odoo-Database: portauth_test
        X-PortAuth-Chain: <base64url JSON array of 4 JWTs>
        Idempotency-Key: <opaque string>
  → bearer auth: request.env.user = agent
  → PortAuthJson2Controller.web_json_2_rpc
      → ingress.capture("purchase.order.line", "write")
          agent? yes · readonly? no → parse → request.portauth_headers = PortAuthHeaders(...)
      → super().web_json_2_rpc(...) → purchase.order.line.write(...)
            W6.1 will call ingress.current() here

agent → POST /json/2/purchase.order.line/search_read, no PortAuth headers
  → capture: readonly? yes → return → 200

human → POST /json/2/purchase.order.line/write, no PortAuth headers
  → capture: agent? no → return → write succeeds as today
```

A serialization retry reruns `capture`, which parses the same headers again and overwrites the attribute with an equal value. Nothing is cached across requests.

## Error handling

- Every ingress refusal is `AccessError`, so the client sees HTTP 403 and a JSON body with `name == "odoo.exceptions.AccessError"` and a message starting `PortAuth ingress:` that names the header and the fault.
- Messages never contain the header value. A 32 KiB blob or a credential never reaches a log line or an error body.
- Size is checked on the raw text before decoding.
- The idempotency key is checked for presence and shape only. Uniqueness is W7.5.
- A request with no `request` object (cron, shell, tests calling the ORM directly) makes `current()` return `None`.

## Testing

**Docker-free, repo root suite (`tests/test_ingress_parse.py`).** Imports `custom_addons/portauth_odoo/ingress.py` by path and feeds `parse_headers` plain dicts. Runs under the existing `python -m unittest discover -s tests`.

- valid chain of four JWTs round-trips in order
- missing chain · missing key · chain not base64url · chain decodes to a non-array · chain decodes to an array with a non-string
- chain of exactly 32768 bytes passes; 32769 fails
- key of 129 characters fails; key with a space fails
- no `IngressError` message contains the header value
- `custom_addons/portauth_odoo/chain_header.py` is byte-identical to `portauth_chain/header.py`

**Odoo `HttpCase` (`custom_addons/portauth_odoo/tests/test_ingress.py`, tag `portauth_odoo`).** `setUpClass` creates one agent user in `group_portauth_agent` and one purchasing user, each with an API key from `res.users.apikeys._generate`. Every test is a real HTTP call through `self.url_open(url, json=..., headers=...)` against the seeded line `purchase_order_line_standard_keyboard`.

| Test | Call | Expect |
| --- | --- | --- |
| W4.3 missing chain | agent, `purchase.order.line/write`, key only | 403, `AccessError`, message names `X-PortAuth-Chain`, `price_unit` unchanged |
| W4.3 missing key | agent, chain only | 403, message names `Idempotency-Key` |
| W4.3 not base64url | agent, chain `not*base64url` | 403, message says `not base64url` |
| W4.3 oversized | agent, 32769-byte chain | 403, message says `exceeds 32768 bytes` |
| W4.2 readable in 3 methods | agent, valid chain and key, to `purchase.order.line/write`, `account.move/action_post` (ids `[]`), `account.payment.register/action_create_payments` (ids `[]`); each method patched on the registry class to record `ingress.current()` before calling through | recorded value equals the sent chain and key, all three |
| agent read passes | agent, `purchase.order.line/search_read`, no headers | 200 |
| W4.4 human, no headers | purchasing user, `write` | 200, new `price_unit` persisted |
| W4.4 human, headers sent | purchasing user, `write` with a chain | 200, headers ignored |
| other routes untouched | purchasing user logged in via the web client, `write` through `/web/dataset/call_kw` | 200 |

Empty recordsets for the bill and payment calls are deliberate: W1.4 has not seeded a bill or journals, and an empty recordset still enters the method body.

**Running.** `scripts/test_odoo_module.sh` copies `portauth_test` to `portauth_test_ci`, runs `odoo -d portauth_test_ci --test-enable --test-tags /portauth_odoo --stop-after-init` in the `odoo` service, and drops the copy. `smoke_test_environment.sh` calls it after the Python suite. CI wiring itself is W1.5.

## Out of scope

Left to their own cards, and said so here on purpose:

- seeding the four agent users and API keys (W1.4)
- the verifier call, decision ID and action input (W5.1)
- the adapters that read `current()` (W6.1–W6.3)
- narrowing what agent users may write outside the protected models (W1.4, W6.4)
- idempotency semantics (W7.5)

## Risks

- **Pinned image differs from the branch head.** Checked on 2026-10-20: identical for `json2.py`. The note cites the image's line numbers. `http.py` and `ir_http.py` were read from the branch only; the call path they define is release-level behaviour, and the W4.2 tests will catch any difference.
- **Odoo's readonly flag is per method.** A method marked readonly that writes anyway would pass ingress. Odoo retries such a call on a read-write cursor and logs a warning; we document this rather than detect it.
- **Controller inheritance.** The re-exposed method must carry a bare `@http.route()` so the parent's route arguments are kept. A route argument given by mistake would replace them all.
