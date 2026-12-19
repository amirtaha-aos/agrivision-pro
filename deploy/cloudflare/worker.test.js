import { test } from 'node:test';
import assert from 'node:assert/strict';
import { EncryptJWT, base64url, jwtDecrypt, generateKeyPair, exportJWK, SignJWT } from 'jose';
import worker from './worker.js';

const origin = 'https://agrivision-pro.pages.dev';
const key = crypto.getRandomValues(new Uint8Array(32));
function environment() {
  const values = new Map();
  return {
    PUBLIC_ORIGIN: origin, AUTH0_ISSUER: 'https://agrivision-test.auth0.com/',
    AUTH0_CLIENT_ID: 'test-client', AUTH0_CLIENT_SECRET: 'test-only', SESSION_SECRET: base64url.encode(key),
    AUTH_SESSIONS: { get: async k => values.get(k), put: async (k, v) => values.set(k, v), delete: async k => values.delete(k) },
    values,
  };
}
async function authenticated(env) {
  env.values.set('session:example', JSON.stringify({ sub: 'auth0|example', name: 'امانی', expires: Date.now() + 60000 }));
  const token = await new EncryptJWT({ sid: 'example' }).setProtectedHeader({ alg: 'dir', enc: 'A256GCM' })
    .setIssuer(origin).setAudience('session').setIssuedAt().setExpirationTime('60s').encrypt(key);
  return `__Host-agrivision-session=${token}`;
}
test('missing configuration never forwards a request', async () => {
  assert.equal((await worker.fetch(new Request(origin), {})).status, 503);
});
test('unauthenticated pages, APIs and WebSocket upgrades are protected', async () => {
  const env = environment();
  for (const path of ['/image-api/api/camera/status', '/mavlink-api/api/telemetry', '/ws/crop-live', '/auth/me']) {
    assert.equal((await worker.fetch(new Request(origin + path), env)).status, 401);
  }
  assert.equal((await worker.fetch(new Request(origin), env)).headers.get('Location'), '/login');
  assert.match(await (await worker.fetch(new Request(origin + '/login'), env)).text(), /Continue with Google/);
});
test('login uses PKCE, nonce, short-lived encrypted transaction and allowlisted connection', async () => {
  const env = environment();
  const result = await worker.fetch(new Request(origin + '/auth/login?connection=google-oauth2&next=//evil.test'), env);
  const location = new URL(result.headers.get('Location'));
  assert.equal(location.origin, 'https://agrivision-test.auth0.com');
  assert.equal(location.searchParams.get('connection'), 'google-oauth2');
  assert.equal(location.searchParams.has('prompt'), false);
  assert.equal(location.searchParams.get('code_challenge_method'), 'S256');
  assert.ok(location.searchParams.get('nonce'));
  assert.ok(env.values.has('transaction:' + location.searchParams.get('state')));
  assert.match(result.headers.get('Set-Cookie'), /HttpOnly; Secure; SameSite=Lax; Max-Age=600/);
});
test('unsolicited OAuth callback and tampered cookie do not create a session', async () => {
  const env = environment();
  const result = await worker.fetch(new Request(origin + '/auth/callback?state=bad&code=bad'), env);
  assert.equal(result.headers.get('Location'), '/login?error=signin');
  assert.equal((await worker.fetch(new Request(origin + '/auth/me', { headers: { Cookie: '__Host-agrivision-session=tampered' } }), env)).status, 401);
});
test('valid session forwards origin with secrets removed and enforces same-origin operations', async () => {
  const env = environment();
  const Cookie = await authenticated(env);
  let forwarded;
  env.AGRIVISION_ORIGIN = { fetch: async req => { forwarded = req; return new Response('frame'); } };
  const result = await worker.fetch(new Request(origin + '/image-api/api/camera/status', { headers: { Cookie, Authorization: 'Bearer secret' } }), env);
  assert.equal(await result.text(), 'frame');
  assert.equal(forwarded.url, 'http://127.0.0.1:8088/image-api/api/camera/status');
  assert.equal(forwarded.headers.get('Cookie'), null);
  assert.equal(forwarded.headers.get('Authorization'), null);
  assert.equal(result.headers.get('Cache-Control'), 'private, no-store');
  assert.equal((await worker.fetch(new Request(origin + '/mavlink-api/api/flight/arm', { method: 'POST', headers: { Cookie, Origin: 'https://elsewhere.test' } }), env)).status, 403);
  assert.equal((await worker.fetch(new Request(origin + '/ws/crop-live', { headers: { Cookie, Origin: 'https://elsewhere.test', Upgrade: 'websocket' } }), env)).status, 403);
});
test('logout revokes the stored session and requires same-origin POST', async () => {
  const env = environment();
  const Cookie = await authenticated(env);
  assert.equal((await worker.fetch(new Request(origin + '/auth/logout', { method: 'POST', headers: { Cookie } }), env)).status, 403);
  const result = await worker.fetch(new Request(origin + '/auth/logout', { method: 'POST', headers: { Cookie, Origin: origin } }), env);
  assert.equal(result.status, 303);
  assert.equal(env.values.has('session:example'), false);
  assert.equal((await worker.fetch(new Request(origin + '/auth/me', { headers: { Cookie } }), env)).status, 401);
});


test('valid Auth0 callback creates a session and rejects replay', async () => {
  const env = environment();
  const beginning = await worker.fetch(new Request(origin + '/auth/login'), env);
  assert.equal(new URL(beginning.headers.get('Location')).searchParams.get('connection'), 'AgriVision-Users');
  assert.equal(new URL(beginning.headers.get('Location')).searchParams.get('prompt'), 'login');
  const transactionCookie = beginning.headers.get('Set-Cookie').split(';')[0];
  const encrypted = transactionCookie.slice(transactionCookie.indexOf('=') + 1);
  const { payload: transaction } = await jwtDecrypt(encrypted, key);
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(transaction.verifier));
  assert.equal(new URL(beginning.headers.get('Location')).searchParams.get('code_challenge'), Buffer.from(digest).toString('base64url'));
  const { privateKey, publicKey } = await generateKeyPair('RS256');
  const jwk = { ...await exportJWK(publicKey), kid: 'test-key', alg: 'RS256', use: 'sig' };
  const idToken = await new SignJWT({ nonce: transaction.nonce, name: 'امانی' })
    .setProtectedHeader({ alg: 'RS256', kid: 'test-key' }).setIssuer(env.AUTH0_ISSUER)
    .setAudience(env.AUTH0_CLIENT_ID).setSubject('auth0|test-amani').setIssuedAt().setExpirationTime('1h').sign(privateKey);
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (target, options) => {
    if (new URL(target).pathname === '/oauth/token') {
      assert.equal(options.headers['Content-Type'], 'application/x-www-form-urlencoded');
      const body = Object.fromEntries(options.body);
      assert.equal(body.code_verifier, transaction.verifier);
      assert.equal(body.redirect_uri, origin + '/auth/callback');
      return Response.json({ id_token: idToken });
    }
    assert.equal(new URL(target).pathname, '/.well-known/jwks.json');
    return Response.json({ keys: [jwk] });
  };
  try {
    const callback = new Request(origin + '/auth/callback?code=test-code&state=' + transaction.state, { headers: { Cookie: transactionCookie } });
    const result = await worker.fetch(callback, env);
    assert.equal(result.headers.get('Location'), '/');
    const sessionCookie = result.headers.getSetCookie().find(value => value.startsWith('__Host-agrivision-session='));
    assert.ok(sessionCookie);
    const identity = await worker.fetch(new Request(origin + '/auth/me', { headers: { Cookie: sessionCookie.split(';')[0] } }), env);
    assert.equal((await identity.json()).name, 'امانی');
    const replay = await worker.fetch(callback, env);
    assert.equal(replay.headers.get('Location'), '/login?error=signin');
  } finally { globalThis.fetch = originalFetch; }
});

test('bridge requires an approved HTTPS origin and a strong key, with no credential forwarding', async () => {
  const env = environment();
  const Cookie = await authenticated(env);
  const headers = { Cookie, Origin: origin, Authorization: 'Bearer test', 'X-AgriVision-Origin-Key':'browser-input' };
  const path = '/image-api/api/camera/status?detail=1';
  const originalFetch = globalThis.fetch;
  let received;
  globalThis.fetch = async request => {
    received = request;
    return new Response('ok', {headers:{'Set-Cookie':'untrusted', 'X-AgriVision-Origin-Key':'untrusted'}});
  };
  try {
    env.ORIGIN_SECRET = 'k'.repeat(48);
    for (const value of ['https://unrelated.test', 'http://host.trycloudflare.com',
      'https://host.trycloudflare.com/different', 'https://host.trycloudflare.com@unrelated.test']) {
      env.ORIGIN_URL = value;
      assert.equal((await worker.fetch(new Request(origin + path, {headers}),env)).status,503);
    }
    env.ORIGIN_URL = 'https://agri-test.trycloudflare.com';
    assert.equal((await worker.fetch(new Request(origin + path, {headers}),{...env,ORIGIN_SECRET:''})).status,503);
    assert.equal(received, undefined);
    const result = await worker.fetch(new Request(origin + path, {headers}),env);
    assert.equal(result.status, 200);
    assert.equal(received.url, env.ORIGIN_URL + path);
    assert.equal(received.redirect, 'manual');
    assert.equal(received.headers.get('Cookie'), null);
    assert.equal(received.headers.get('Authorization'), null);
    assert.equal(received.headers.get('X-AgriVision-Origin-Key'), env.ORIGIN_SECRET);
    assert.equal(received.headers.get('Origin'), 'http://127.0.0.1:8088');
    assert.equal(result.headers.get('Set-Cookie'), null);
    assert.equal(result.headers.get('X-AgriVision-Origin-Key'), null);
  } finally { globalThis.fetch = originalFetch; }
});

test('the Pages shell is session protected and sends no credentials to static assets', async()=>{
  const env = environment();
  let called=0;
  env.ASSETS={fetch:async r=>{
    called++;
    assert.equal(r.headers.get('Cookie'),null);
    return new Response('AgriVision dashboard');
  }};
  const url = origin + '/static/js/main.test.js';
  assert.equal((await worker.fetch(new Request(url),env)).status,303);
  assert.equal(called,0);
  const Cookie = await authenticated(env);
  assert.equal(await (await worker.fetch(new Request(url,{headers:{Cookie}}),env)).text(),'AgriVision dashboard');
  assert.equal(called,1);
});
test('only the station can attach, and viewer traffic cannot command hardware', async()=>{
  const env=environment();
  env.ORIGIN_SECRET='a'.repeat(64);
  const calls=[];
  env.FIELD_STATION={idFromName:()=>1,get:()=>({fetch:async (r,config)=>{
    calls.push(new Request(r,config));
    return new Response('ok');
  }})};
  const Cookie=await authenticated(env);
  const health=origin+'/_station/health';
  assert.equal((await worker.fetch(new Request(health,{headers:{Cookie}}),env)).status,403);
  const proof={'X-AgriVision-Origin-Key':env.ORIGIN_SECRET};
  assert.equal((await worker.fetch(new Request(health,{headers:{...proof,Origin:origin}}),env)).status,403);
  assert.equal((await worker.fetch(new Request(health,{headers:proof}),env)).status,200);
  assert.equal(calls[0].headers.get('X-AgriVision-Origin-Key'),null);
  for (const path of ['/mavlink-api/api/flight/arm','/image-api/api/camera/start','/mavlink-api/api/connection/connect','/mavlink-api/api/mission/upload-active']) {
    const request=new Request(origin+path,{method:'POST',headers:{Origin:origin,Cookie}});
    assert.equal((await worker.fetch(request,env)).status,403);
  }
  const result=await worker.fetch(new Request(origin+'/mavlink-api/api/operations/plan',{method:'POST',
    headers:{Origin:origin,Cookie,Authorization:'opaque','content-type':'application/json'},body:'{}'}),env);
  assert.equal(result.status,200);
  assert.equal(calls.length,2);
  assert.equal(calls[1].headers.get('Cookie'),null);
  assert.equal(calls[1].headers.get('Authorization'),null);
  assert.equal(await calls[1].text(),'{}');
});

test('the passkey choice opens the database connection without leaking provider error details', async () => {
  const env = environment();
  const login = await worker.fetch(new Request(origin + '/login'), env);
  assert.match(await login.text(), /Password or passkey/);
  const beginning = await worker.fetch(new Request(origin + '/auth/login'), env);
  const Cookie = beginning.headers.get('Set-Cookie').split(';')[0];
  const state = new URL(beginning.headers.get('Location')).searchParams.get('state');
  const callback = new Request(origin + '/auth/callback?state=' + state +
    '&error=access_denied&error_description=private-data', {headers:{Cookie}});
  const denied = await worker.fetch(callback, env);
  assert.equal(denied.headers.get('Location'), '/login?error=denied');
  assert.match(denied.headers.get('Set-Cookie'), /Max-Age=0/);
  assert.ok(![...env.values.keys()].some(k => k.startsWith('session:')));
});

test('operator check uses fixed endpoints, never exposes responses or forwards secrets', async () => {
  const env = environment();
  env.ORIGIN_SECRET = 'k'.repeat(64);
  const headers = {'X-AgriVision-Origin-Key':env.ORIGIN_SECRET};
  const url = origin + '/_station/check';
  const calls = [];
  env.FIELD_STATION = {idFromName:()=>1, get:()=>({fetch:async (target, options)=>{
    const req = new Request(target,options);
    assert.equal(req.headers.has('X-AgriVision-Origin-Key'),false);
    calls.push(new URL(req.url).pathname);
    return Response.json({source:'private'}, {status:calls.length===2 ? 503 : 200});
  }})};
  assert.equal((await worker.fetch(new Request(url),env)).status,403);
  assert.equal((await worker.fetch(new Request(url+'?path=/api/telemetry',{headers}),env)).status,403);
  const degraded = await worker.fetch(new Request(url,{headers}),env);
  assert.deepEqual(calls,['/image-api/api/camera/status','/mavlink-api/api/connection/status']);
  assert.equal(degraded.status,503);
  assert.deepEqual(await degraded.json(),{vision:true,telemetry:false});
  assert.equal((await worker.fetch(new Request(url,{headers}),env)).status,200);
});
