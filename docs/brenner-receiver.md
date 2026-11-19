# Historical Brenner receiver design

This document name is retained for links from historical W9 planning material.
The standalone Python/SQLite Brenner receiver described by that work has been
removed.

The current supplier receiver is implemented by the shared `portauth_odoo`
addon and runs in an independent Odoo deployment. Caldwell and Brenner use the
same container image, addon, authorization helpers, and test suite; only their
company-owned databases, keys, verifier state, and configuration differ.

See [the symmetric deployment guide](brenner-odoo-local.md) for current setup,
verification, and operations.
