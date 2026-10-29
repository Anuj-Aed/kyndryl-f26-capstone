// Capstone extension to the pinned issuer. Registration tracks revocation;
// every business receiver must still verify permissions and attenuation.
import { Router } from 'express';
import * as jose from 'jose';
import crypto from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import { getPool } from '../db/pool.js';
import { requireAdminAuth } from '../middleware/auth.js';

const SIGNERS = Object.freeze({
  'agent:buyer-coordinator': 'coordinator.json',
  'agent:buyer-procurement': 'procurement.json',
  'agent:buyer-ap': 'ap.json',
});
const router = Router();
const digest = token => crypto.createHash('sha256').update(token).digest('hex');
const fail = () => { throw Object.assign(new Error('invalid_registration'), {code:'invalid_registration'}); };
const audience = value => typeof value === 'string' ? [value] : value;
const canonical = value => JSON.stringify(value, (_, v) => v && typeof v === 'object' && !Array.isArray(v)
    ? Object.fromEntries(Object.keys(v).sort().map(k => [k,v[k]])) : v);

export async function registerChain(credentials) {
  if (!Array.isArray(credentials) || credentials.length < 2 || credentials.length > 5
      || credentials.some(t => typeof t !== 'string' || t.length > 32768)
      || credentials.join('').length > 131072) fail();
  const pool = getPool();
  const rootHeader = jose.decodeProtectedHeader(credentials[0]);
  const { rows: keys } = await pool.query('SELECT public_jwk FROM portauth_signing_keys WHERE kid = $1', [rootHeader.kid]);
  if (keys.length !== 1) fail();
  const root = (await jose.jwtVerify(credentials[0], await jose.importJWK(keys[0].public_jwk, 'ES256'),
                                    {issuer: process.env.ISSUER_ID, algorithms: ['ES256']})).payload;
  const chain = [root];
  for (let i = 1; i < credentials.length; i++) {
    const hints = jose.decodeJwt(credentials[i]);
    const filename = SIGNERS[hints.iss];
    if (!filename) fail();
    const jwks = JSON.parse(await fs.readFile(path.join(process.env.PORTAUTH_DELEGATE_JWKS_DIR || '/srv/jwks', filename), 'utf8'));
    if (!Array.isArray(jwks.keys) || jwks.keys.length !== 1 || jwks.keys.some(k => k.d || k.kty !== 'EC' || k.crv !== 'P-256')) fail();
    const claims = (await jose.jwtVerify(credentials[i], jose.createLocalJWKSet(jwks),
                                        {issuer: hints.iss, algorithms: ['ES256']})).payload;
    const parent = chain.at(-1);
    if (claims.iss !== parent.sub || claims.delegatedFrom !== parent.jti || chain.some(p => p.jti === claims.jti)
        || !Number.isInteger(claims.exp) || claims.exp > parent.exp || typeof claims.jti !== 'string'
        || !claims.jti.startsWith('urn:uuid:') || claims.jti.length > 200 || typeof claims.sub !== 'string'
        || !Number.isInteger(claims.iat) || (claims.nbf !== undefined && !Number.isInteger(claims.nbf))
        || !Array.isArray(claims.permissions) || !Array.isArray(claims.constraints)
        || canonical(audience(claims.aud)) !== canonical(audience(root.aud))) fail();
    chain.push(claims);
  }
  const cr = await pool.connect();
  try {
    await cr.query('BEGIN');
    const {rows} = await cr.query('SELECT * FROM portauth_issued_credentials WHERE credential_id = $1 FOR UPDATE', [root.jti]);
    const stored = rows[0];
    if (!stored || stored.revoked || stored.issuer_id !== root.iss || stored.agent_id !== root.sub
        || canonical(stored.permissions) !== canonical(root.permissions)
        || canonical(stored.constraints) !== canonical(root.constraints)
        || new Date(stored.valid_until).getTime() < Date.now()
        || Math.floor(new Date(stored.valid_until).getTime()/1000) !== root.exp
        || canonical(audience(stored.audience?.startsWith('[') ? JSON.parse(stored.audience) : stored.audience)) !== canonical(audience(root.aud))) fail();
    for (let i = 1; i < chain.length; i++) {
      const c = chain[i];
      if ((await cr.query('SELECT 1 FROM portauth_issued_credentials WHERE credential_id = $1', [c.jti])).rowCount) fail();
      const existing = await cr.query('SELECT token_sha256, revoked FROM portauth_delegated_credentials WHERE credential_id = $1 FOR UPDATE', [c.jti]);
      if (existing.rows.length && (existing.rows[0].revoked || existing.rows[0].token_sha256 !== digest(credentials[i]))) fail();
      if (i > 1) {
        const parent = await cr.query('SELECT revoked FROM portauth_delegated_credentials WHERE credential_id = $1 FOR UPDATE', [c.delegatedFrom]);
        if (parent.rows.length !== 1 || parent.rows[0].revoked) fail();
      }
      await cr.query(`INSERT INTO portauth_delegated_credentials
        (credential_id, issuer_id, agent_id, parent_id, root_id, token_sha256, valid_from, valid_until)
        VALUES ($1,$2,$3,$4,$5,$6,to_timestamp($7),to_timestamp($8))
        ON CONFLICT (credential_id) DO NOTHING`,
        [c.jti,c.iss,c.sub,c.delegatedFrom,root.jti,digest(credentials[i]),c.nbf || c.iat,c.exp]);
      // Recheck after a concurrent insert; registration never replaces or unrevokes.
      const current = await cr.query('SELECT token_sha256, revoked FROM portauth_delegated_credentials WHERE credential_id = $1 FOR UPDATE', [c.jti]);
      if (current.rows[0].revoked || current.rows[0].token_sha256 !== digest(credentials[i])) fail();
    }
    await cr.query('COMMIT');
    return {registered: true, credentialId: chain.at(-1).jti};
  } catch (err) { await cr.query('ROLLBACK'); throw err; }
  finally { cr.release(); }
}

router.post('/register', requireAdminAuth, async (req,res) => {
  try { res.status(201).json(await registerChain(req.body?.credentials)); }
  catch (err) {
    const invalid = err.code === 'invalid_registration' || String(err.code || '').startsWith('ERR_J');
    res.status(invalid ? 400 : 503).json({error:invalid ? 'invalid_registration' : 'registration_unavailable'});
  }
});
router.post('/revoke', requireAdminAuth, async (req,res) => {
  if (typeof req.body?.credentialId !== 'string') return res.status(400).json({error:'invalid_request'});
  try {
  const result = await getPool().query(`UPDATE portauth_delegated_credentials SET revoked = TRUE
                                       WHERE credential_id = $1 RETURNING credential_id`, [req.body.credentialId]);
  res.status(result.rowCount ? 200 : 404).json({revoked: Boolean(result.rowCount)});
  } catch (_) { res.status(503).json({error:'revocation_unavailable'}); }
});
router.post('/:issuer/introspect', async (req,res) => {
  const issuer = req.params.issuer;
  if (!SIGNERS[issuer] || typeof req.body?.credentialId !== 'string'
      || !/^[0-9a-f]{64}$/.test(req.body?.credentialHash || '')) return res.status(400).json({error:'invalid_request'});
  try {
    const {rows} = await getPool().query(`WITH RECURSIVE lineage AS (
      SELECT credential_id,parent_id,root_id,revoked,valid_from,valid_until FROM portauth_delegated_credentials
      WHERE credential_id = $1 AND issuer_id = $2 AND token_sha256 = $3
      UNION ALL SELECT p.credential_id,p.parent_id,p.root_id,p.revoked,p.valid_from,p.valid_until
      FROM portauth_delegated_credentials p JOIN lineage c ON c.parent_id = p.credential_id)
      SELECT COUNT(*)::int AS depth, BOOL_AND(NOT revoked AND NOW() >= valid_from AND NOW() < valid_until) AS active,
             (SELECT NOT r.revoked AND NOW() >= r.valid_from AND NOW() < r.valid_until
              FROM portauth_issued_credentials r WHERE r.credential_id = (SELECT root_id FROM lineage LIMIT 1)) AS root_active
      FROM lineage`, [req.body.credentialId,issuer,req.body.credentialHash]);
    const active = rows[0].depth > 0 && rows[0].active === true && rows[0].root_active === true;
    res.json({active, revoked: !active, credentialId:req.body.credentialId});
  } catch (_) { res.status(503).json({error:'introspection_unavailable'}); }
});
export default router;
