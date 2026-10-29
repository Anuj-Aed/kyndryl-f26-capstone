"""Live registration is explicit; the offline wallet/mint contract is unchanged."""
import json
import os
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class RegistrationError(RuntimeError):
    pass


def register_chain(credentials, *, environ=None, allow_invalid=False):
    env = os.environ if environ is None else environ
    key = env.get('PORTAUTH_ISSUER_KEY', 'dev-issuer-key-change-me')
    url = env.get('PORTAUTH_ISSUER_URL', 'http://127.0.0.1:3100').rstrip('/')
    request = Request(url + '/credentials/delegations/register',
                      data=json.dumps({'credentials': list(credentials)}).encode(),
                      headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'}, method='POST')
    try:
        with build_opener(_NoRedirect()).open(request, timeout=10) as response:
            raw = response.read(65537)
            if len(raw) > 65536:
                raise RegistrationError('Registration response exceeded size limit')
            value = json.loads(raw)
            if response.status != 201 or not isinstance(value, dict) or value.get('registered') is not True:
                raise RegistrationError('Issuer did not confirm delegation registration')
            return value
    except HTTPError as exc:
        status = exc.code
        exc.close()
        if allow_invalid and status == 400:
            return None
        raise RegistrationError(f'Delegation registration failed (HTTP {status})') from None
    except RegistrationError:
        raise
    except Exception:
        raise RegistrationError('Delegation registration unavailable') from None


def register_fixture_prefixes(credentials, *, environ=None):
    """Register valid prefixes of deliberate negative fixtures; receivers still decide."""
    for length in range(2, len(credentials) + 1):
        if register_chain(credentials[:length], environ=environ, allow_invalid=True) is None:
            break
