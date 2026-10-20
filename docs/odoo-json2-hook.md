# Where PortAuth hooks into Odoo's JSON-2 endpoint (W4.1)

## Image

Checked against `odoo:19.0@sha256:dd9013e669caaa23d26765dc55814655eaeecca7cfc2c265dbabae913bce22fd`, Odoo build `19.0-20260926`. Line numbers below are from that image. If the digest in `docker-compose.yml` changes, re-check them.

## File and class

Odoo 19 moved the RPC endpoints out of `base` into an auto-installed addon named `rpc`, which is in Odoo's default `--load` list (`base,rpc,web`).

- File: `/usr/lib/python3/dist-packages/odoo/addons/rpc/controllers/json2.py`
- Class: `WebJson2Controller`
- Method: `web_json_2_rpc`

The route decorator starts at line 49 and `def web_json_2_rpc(` is line 57:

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

The `with_context` call, `Model = request.env[__model__].with_context(context)`, is line 66. `_web_json_2_rpc_readonly` starts at line 23. It walks the model's MRO and returns the method's `_readonly` attribute (set by `@api.readonly`), else `False`.

`custom_addons/portauth_odoo/controllers/json2.py` subclasses `WebJson2Controller`, re-exposes `web_json_2_rpc` with a bare `@http.route()` (which inherits the parent's route), calls `ingress.capture(__model__, __method__)`, then calls `super()`.

## The call path for one request

```
Request._serve_db
  -> ir.http._match                       find the rule
  -> ir.http._authenticate                auth='bearer' -> _auth_method_bearer:
                                          res.users.apikeys._check_credentials -> request.update_env(user=uid)
  -> ir.http._pre_dispatch(rule, args)    extension point; args = {'__model__', '__method__'}
  -> Json2Dispatcher.dispatch             JSON body -> request.params
  -> ir.http._dispatch -> endpoint        web_json_2_rpc -> the model method
```

Headers are reachable everywhere on this path as `request.httprequest.headers`. The database comes from `X-Odoo-Database` in `Request._get_session_and_dbname`.

Two properties of the path matter for a hook:

- **Retries.** `Request._serve_db` wraps the whole serve in `odoo.service.model.retrying`. On a serialization failure it reruns authentication, pre-dispatch and the controller. A hook must be deterministic and must not write anywhere.
- **Errors.** `Json2Dispatcher.handle_error` turns a `UserError` subclass into HTTP `exc.http_status` with a JSON body from `serialize_exception` (`name`, `message`, `arguments`, `context`, `debug`). `AccessError` gives 403.

## The trap: the env context is replaced

`web_json_2_rpc` calls `with_context(context)` with the body's `context`, default empty. A positional dict replaces the whole context. Anything a pre-dispatch hook puts into `request.env.context` is dropped before the method runs.

So the headers ride on the `request` object, not in the context. `odoo.http.Request` defines no `__slots__`, so an attribute can be set on it. `ingress.capture` stores the parsed headers as `request.portauth_headers`; `ingress.current()` reads them back.

## Reading the headers inside a protected method

`current()` returns the headers `capture` stashed on this request, or `None` outside an HTTP request or when none were captured (a human user, or a read-only call). A WBS 6 adapter on a protected method will write:

```python
from odoo.exceptions import AccessError
from odoo.addons.portauth_odoo import ingress

headers = ingress.current()
if headers is None:
    raise AccessError("PortAuth: this operation needs a credential chain")
# headers.chain, headers.raw_chain, headers.idempotency_key -> W5.1 authorization function
```

`headers.chain` is the decoded tuple of JWT strings, `headers.raw_chain` is the header value as sent, and `headers.idempotency_key` is the `Idempotency-Key` value.

## Fallback hook

If overriding the controller ever stops working (for example Odoo renames `web_json_2_rpc`), override `ir.http._pre_dispatch(rule, args)`. It is a classmethod on the `ir.http` model. Filter on `rule.endpoint.routing['type'] == 'json2'`; `args['__model__']` and `args['__method__']` are available. It runs after authentication and before the body is parsed, so it sees the same things the controller override does. The same context trap applies: store the headers on `request`.

## What ingress checks, and what it does not

Ingress applies to a request made by a user in the `portauth_odoo.group_portauth_agent` group, for a method that is not `@api.readonly`. Human users, admins and read-only calls pass untouched. For an agent write it checks the shape of the two headers:

- `X-PortAuth-Chain` is present, at most 32768 bytes, base64url, and decodes to a non-empty JSON array of strings.
- `Idempotency-Key` is present and 1 to 128 printable ASCII characters.

Any failure is an `AccessError` (HTTP 403) whose message starts `PortAuth ingress: ` and names the header, never its value.

Ingress does not:

- call the PortAuth engine;
- verify signatures or check constraints on the chain;
- give the idempotency key any meaning (no deduplication, no replay detection).

Those belong to W5.1 and later. Valid headers only mean "well-formed, ready to hand to the authorization function".

Known gap: ingress is bound to the JSON-2 route. The legacy `/jsonrpc` and `/xmlrpc/2/object` routes (still served by the `rpc` addon, deprecated, removal scheduled for Odoo 22) and the web-client `/web/dataset/call_kw` route are not guarded. An API key works as the password for non-interactive auth, so an agent that holds an API key or a password can write through these routes with no chain, for example `execute_kw(..., 'purchase.order.line', 'write', ...)`. The protected-method adapters (WBS 6) will deny when `ingress.current()` is `None`, which covers the three protected methods. Refusing agent users on every non-JSON-2 route is a follow-up (owning card: W6.4 policy map, or W1.4 access rights).
