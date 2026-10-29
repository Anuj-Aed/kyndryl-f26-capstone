// Apply narrow tracked extensions only AFTER the upstream source SHA-256 check.
import fs from 'node:fs';
import path from 'node:path';
const base = process.argv[2];
function replace(file, from, to) {
  const p = path.join(base,file), text = fs.readFileSync(p,'utf8');
  if (text.split(from).length !== 2) throw new Error(`Upstream extension anchor changed: ${file}`);
  fs.writeFileSync(p,text.replace(from,to));
}
const issuer='portauth-issuer/src/', engine='portauth-engine/src/';
const schema=path.join(base,issuer,'schemas/issue-request.json');
const data=JSON.parse(fs.readFileSync(schema,'utf8'));
data.properties.audience={anyOf:[{type:'string',minLength:1},{type:'array',minItems:1,uniqueItems:true,items:{type:'string',minLength:1}}]};
fs.writeFileSync(schema,JSON.stringify(data,null,2));
replace(issuer+'services/credentialIssuer.js','agentId, audience, JSON.stringify(permissions)',
        'agentId, (Array.isArray(audience) ? JSON.stringify(audience) : audience), JSON.stringify(permissions)');
replace(issuer+'index.js','import credentialsRouter from "./routes/credentials.js";',
        'import credentialsRouter from "./routes/credentials.js";\nimport delegationsRouter from "./routes/delegations.js";');
replace(issuer+'index.js','app.use("/credentials", credentialsRouter);',
        'app.use("/credentials/delegations", delegationsRouter);\napp.use("/credentials", credentialsRouter);\napp.get("/integration/capabilities", (_req,res) => res.json({extensionVersion:"1", sourceRevision:process.env.PORTAUTH_SOURCE_COMMIT, capabilities:["multi_audience_root","registered_delegations"]}));');
replace(engine+'services/credentialVerifier.js','SELECT jwks_uri\n','SELECT jwks_uri, metadata\n');
replace(engine+'services/credentialVerifier.js','    const jwks = await fetchJWKS(claims.iss, issuerMetadata?.jwks_uri || null);',
        '    if (!issuerMetadata) throw Object.assign(new Error("Issuer is not trusted"), {code:"issuer_untrusted"});\n    const jwks = await fetchJWKS(claims.iss, issuerMetadata.jwks_uri || null);');
replace(engine+'services/credentialVerifier.js','  } catch (err) {\n    if (err.code === "ERR_JWKS_NO_MATCHING_KEY"',
        '  } catch (err) {\n    if (err.code === "issuer_untrusted") return {verified:false,error:"Issuer is not trusted",errorCode:"issuer_untrusted"};\n    if (err.code === "ERR_JWKS_NO_MATCHING_KEY"');
replace(engine+'services/credentialVerifier.js','            revocation_retries\n','            revocation_retries, metadata\n');
replace(engine+'services/credentialVerifier.js','options.introspectionUrl || deriveDefaultIntrospectionUrl(claims.iss)',
        'issuerRows[0].metadata?.introspectionUrl || deriveDefaultIntrospectionUrl(claims.iss)');
replace(engine+'services/credentialVerifier.js','      credentialId: claims.jti,\n      config:',
        '      credentialId: claims.jti,\n      credentialHash: crypto.createHash("sha256").update(credential).digest("hex"),\n      config:');
replace(engine+'services/revocationClient.js','  credentialId,\n  config,','  credentialId,\n  credentialHash,\n  config,');
replace(engine+'services/revocationClient.js','JSON.stringify({ credentialId })','JSON.stringify({ credentialId, credentialHash })');
replace(engine+'services/revocationClient.js','      return { outcome: "active" };',
        '      if (body.active === true && body.revoked === false) return { outcome: "active" };\n      lastErrorMessage = "malformed introspection response";\n      continue;');
replace(engine+'services/delegationVerifier.js','import { verifyCredential }','import { decodeJwt } from "jose";\nimport { verifyCredential }');
replace(engine+'services/delegationVerifier.js','  let parentPayload = null;',
        '  if (process.env.PORTAUTH_REQUIRED_ROOT_ISSUER) {\n    try { if (decodeJwt(credentials[0]).iss !== process.env.PORTAUTH_REQUIRED_ROOT_ISSUER)\n      return {verified:false,error:"Root issuer is not trusted",errorCode:"issuer_untrusted"}; }\n    catch (_) { return {verified:false,error:"Malformed root",errorCode:"credential_incomplete"}; }\n  }\n  let parentPayload = null;');
replace(engine+'services/delegationVerifier.js','    const result = await verifyCredential(credentials[i],',
        '    if (parentPayload) {\n      try { const hint = decodeJwt(credentials[i]);\n        if (hint.iss !== parentPayload.agentId || hint.delegatedFrom !== parentPayload.credentialId)\n          return {verified:false,error:"Delegation continuity failed",errorCode:"delegation_chain_broken",chainDepth:i};\n      } catch (_) { return {verified:false,error:"Malformed delegation",errorCode:"credential_incomplete",chainDepth:i}; }\n    }\n    const result = await verifyCredential(credentials[i],');
replace(engine+'index.js','{ status: "ok", service: "portauth-engine" }',
        '{status:"ok",service:"portauth-engine",sourceRevision:process.env.PORTAUTH_SOURCE_COMMIT,extensionVersion:"1",audience:process.env.PORTAUTH_EVALUATOR_ID,revocationFailureMode:process.env.PORTAUTH_TIER1_REVOCATION_FAILURE_MODE,requiredRootIssuer:process.env.PORTAUTH_REQUIRED_ROOT_ISSUER}');
fs.copyFileSync(new URL('./delegations.js',import.meta.url),path.join(base,issuer,'routes/delegations.js'));
fs.copyFileSync(new URL('./090-capstone-delegations.sql',import.meta.url),path.join(base,'portauth-db/migrations/090-capstone-delegations.sql'));
