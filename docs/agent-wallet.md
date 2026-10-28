# Agent wallet and delegator

`portauth_chain.wallet.Wallet` loads a credential chain and the current agent's
private signing key. `portauth_chain.delegator.Delegator` builds a child from
the wallet's leaf credential, rejects a widening with `check_attenuation`,
signs the child, and appends it to the in-memory chain.

The chain file may be a raw JWT, a JSON array of JWT strings, or an object with
a `credentials` array (the format used by the fixture writer). Saving writes
the latter format and restricts file permissions to the owner where supported.
Keep chain files and private-key environment values out of source control.

```python
from datetime import datetime, timezone

from portauth_chain.delegator import Delegator
from portauth_chain.profiles import AGENTS, d1_claims
from portauth_chain.wallet import Wallet

wallet = Wallet.load(".portauth/root.jwt", "coordinator")
now = datetime.now(timezone.utc)
profile = d1_claims(wallet.parent_claims, now)

Delegator(wallet).mint_child(
    AGENTS["procurement"],
    profile["permissions"],
    profile["constraints"],
    now,
)
wallet.save(".portauth/chain.json")
```

The wallet key name must identify the agent in the chain's leaf credential;
the key is loaded through the existing `PORTAUTH_KEY_<NAME>` environment
variable. After delegation, the wallet leaf belongs to the child agent. Load
that chain with the child's key before delegating again.
Both `Delegator.mint_child()` and `Wallet.append()` enforce this: reusing the
previous agent's wallet raises `DelegationError` or `WalletError`, respectively,
and preserves its chain. Minting refuses the stale identity before signing.
The original wallet can still save the delegated chain for the next agent.

The wallet checks chain-link continuity and attenuation, and verifies a newly
appended child's ES256 signature against its own public key. It does **not**
verify imported credentials' issuer signatures, expiry, revocation, or
audience with PortAuth. The PortAuth engine remains the authority for those
checks when the chain is used.
