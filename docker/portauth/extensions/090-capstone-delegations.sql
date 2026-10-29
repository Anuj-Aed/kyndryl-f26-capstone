CREATE TABLE IF NOT EXISTS portauth_delegated_credentials (
 credential_id TEXT PRIMARY KEY,
 issuer_id TEXT NOT NULL,
 agent_id TEXT NOT NULL,
 parent_id TEXT NOT NULL,
 root_id TEXT NOT NULL REFERENCES portauth_issued_credentials(credential_id),
 token_sha256 TEXT NOT NULL,
 valid_from TIMESTAMPTZ NOT NULL,
 valid_until TIMESTAMPTZ NOT NULL,
 revoked BOOLEAN NOT NULL DEFAULT FALSE,
 registered_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS portauth_delegated_root ON portauth_delegated_credentials(root_id);
