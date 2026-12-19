import { createRemoteJWKSet, jwtVerify, EncryptJWT, jwtDecrypt, base64url } from 'jose';
import { loginPage } from './login.js';

const SESSION = '__Host-agrivision-session';
const TRANSACTION = '__Host-agrivision-transaction';
const SESSION_SECONDS = 3600;
const keySets = new Map();
const headers = {
  'Cache-Control': 'private, no-store',
  'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'no-referrer',
  'X-Frame-Options': 'DENY',
};

function response(body, status = 200, extra = {}) {
  return new Response(body, { status, headers: { ...headers, ...extra } });
}
function redirect(location, cookies = []) {
  const result = response(null, 303, { Location: location });
  for (const cookie of cookies) result.headers.append('Set-Cookie', cookie);
  return result;
}
function cookie(name, value, age) {
  return `${name}=${value}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=${age}`;
}
function readCookie(request, name) {
  const values = (request.headers.get('Cookie') || '').split(';');
  return values.map(value => value.trim()).find(value => value.startsWith(name + '='))?.slice(name.length + 1);
}
function random() {
  return base64url.encode(crypto.getRandomValues(new Uint8Array(32)));
}
function configuration(env) {
  const origin = new URL(env.PUBLIC_ORIGIN);
  const issuer = new URL(env.AUTH0_ISSUER);
  const key = base64url.decode(env.SESSION_SECRET);
  if (origin.protocol !== 'https:' || origin.origin !== env.PUBLIC_ORIGIN ||
      issuer.protocol !== 'https:' || issuer.pathname !== '/' || issuer.search || issuer.hash ||
      issuer.username || issuer.password || !env.AUTH0_CLIENT_ID || !env.AUTH0_CLIENT_SECRET ||
      key.length !== 32 || !env.AUTH_SESSIONS) throw new Error('Invalid gateway configuration');
  return { origin: origin.origin, issuer: issuer.origin + '/', key };
}
async function seal(payload, config, purpose, age) {
  return new EncryptJWT(payload).setProtectedHeader({ alg: 'dir', enc: 'A256GCM' })
    .setIssuer(config.origin).setAudience(purpose).setIssuedAt().setExpirationTime(`${age}s`)
    .encrypt(config.key);
}
async function unseal(value, config, purpose) {
  if (!value || value.length > 4096) return null;
  try {
    const { payload } = await jwtDecrypt(value, config.key, {
      issuer: config.origin, audience: purpose,
      keyManagementAlgorithms: ['dir'], contentEncryptionAlgorithms: ['A256GCM'],
    });
    return payload;
  } catch { return null; }
}
function destination(value) {
  // Only accept local paths, including a query or fragment.
  return typeof value === 'string' && value.startsWith('/') &&
    !value.startsWith('//') && !/[\\\r\n]/.test(value) && value.length < 2048 ? value : '/';
}
async function session(request, env, config) {
  const payload = await unseal(readCookie(request, SESSION), config, 'session');
  if (!payload?.sid) return null;
  const raw = await env.AUTH_SESSIONS.get('session:' + payload.sid);
  if (!raw) return null;
  const data = JSON.parse(raw);
  return data.expires > Date.now() ? { ...data, sid: payload.sid } : null;
}
async function begin(request, env, config) {
  const url = new URL(request.url);
  const state = random();
  const verifier = random();
  const nonce = random();
  const challenge = base64url.encode(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier)));
  await env.AUTH_SESSIONS.put('transaction:' + state, nonce, { expirationTtl: 600 });
  const encrypted = await seal({ state, verifier, nonce, next: destination(url.searchParams.get('next')) }, config, 'transaction', 600);
  const target = new URL('authorize', config.issuer);
  target.search = new URLSearchParams({ client_id: env.AUTH0_CLIENT_ID, response_type: 'code',
    redirect_uri: config.origin + '/auth/callback', scope: 'openid profile email',
    code_challenge: challenge, code_challenge_method: 'S256', state, nonce }).toString();
  const connection = url.searchParams.get('connection') === 'google-oauth2' ? 'google-oauth2' : 'AgriVision-Users';
  target.searchParams.set('connection', connection);
  return redirect(target.href, [cookie(TRANSACTION, encrypted, 600)]);
}
async function callback(request, env, config) {
  const url = new URL(request.url);
  const transaction = await unseal(readCookie(request, TRANSACTION), config, 'transaction');
  const clear = cookie(TRANSACTION, '', 0);
  if (!transaction || url.searchParams.get('state') !== transaction.state ||
      !url.searchParams.get('code') || url.searchParams.has('error')) return redirect('/login?error=signin', [clear]);
  const stored = await env.AUTH_SESSIONS.get('transaction:' + transaction.state);
  await env.AUTH_SESSIONS.delete('transaction:' + transaction.state);
  if (stored !== transaction.nonce) return redirect('/login?error=signin', [clear]);
  try {
    const tokens = await fetch(new URL('oauth/token', config.issuer), {
      method: 'POST', redirect: 'error', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ grant_type: 'authorization_code', client_id: env.AUTH0_CLIENT_ID,
        client_secret: env.AUTH0_CLIENT_SECRET, code: url.searchParams.get('code'),
        code_verifier: transaction.verifier, redirect_uri: config.origin + '/auth/callback' }),
    });
    if (!tokens.ok) throw new Error('Token exchange failed');
    const token = (await tokens.json()).id_token;
    if (!keySets.has(config.issuer)) keySets.set(config.issuer, createRemoteJWKSet(new URL('.well-known/jwks.json', config.issuer)));
    const { payload } = await jwtVerify(token, keySets.get(config.issuer), {
      issuer: config.issuer, audience: env.AUTH0_CLIENT_ID, algorithms: ['RS256'], requiredClaims: ['exp', 'iat', 'sub', 'nonce'],
    });
    if (payload.nonce !== transaction.nonce || typeof payload.sub !== 'string' ||
        payload.azp && payload.azp !== env.AUTH0_CLIENT_ID || Array.isArray(payload.aud) && payload.aud.length > 1 && !payload.azp) {
      throw new Error('Invalid identity');
    }
    const sid = random();
    const maxAge = Math.min(SESSION_SECONDS, Math.floor(payload.exp - Date.now() / 1000));
    if (maxAge < 60) throw new Error('Identity is expiring');
    await env.AUTH_SESSIONS.put('session:' + sid, JSON.stringify({
      sub: payload.sub, name: String(payload.name || payload.nickname || 'AgriVision user').slice(0, 120),
      expires: Date.now() + maxAge * 1000,
    }), { expirationTtl: maxAge });
    return redirect(destination(transaction.next), [clear, cookie(SESSION, await seal({ sid }, config, 'session', maxAge), maxAge)]);
  } catch {
    return redirect('/login?error=signin', [clear]);
  }
}

export default {
  async fetch(request, env) {
    let config;
    try { config = configuration(env); }
    catch { return response('AgriVision sign-in is awaiting account configuration.', 503); }
    const url = new URL(request.url);
    if (url.origin !== config.origin) return response('Use the configured AgriVision address.', 404);
    if (url.pathname === '/login' && request.method === 'GET') {
      return response(loginPage(url.searchParams.has('error')), 200, {
        'Content-Type': 'text/html; charset=utf-8',
        'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
      });
    }
    if (url.pathname === '/auth/login' && request.method === 'GET') return begin(request, env, config);
    if (url.pathname === '/auth/callback' && request.method === 'GET') return callback(request, env, config);
    const user = await session(request, env, config);
    if (url.pathname === '/auth/logout' && request.method === 'POST') {
      if (request.headers.get('Origin') !== config.origin) return response('Untrusted request origin.', 403);
      if (user) await env.AUTH_SESSIONS.delete('session:' + user.sid);
      const target = new URL('v2/logout', config.issuer);
      target.search = new URLSearchParams({ client_id: env.AUTH0_CLIENT_ID, returnTo: config.origin + '/login' }).toString();
      return redirect(target.href, [cookie(SESSION, '', 0), cookie(TRANSACTION, '', 0)]);
    }
    if (!user) {
      if (url.pathname.startsWith('/auth/') || url.pathname.startsWith('/ws/') || url.pathname.startsWith('/image-api/') || url.pathname.startsWith('/mavlink-api/')) {
        return response(JSON.stringify({ error: 'sign_in_required' }), 401, { 'Content-Type': 'application/json' });
      }
      return redirect('/login');
    }
    if (url.pathname === '/auth/me') return response(JSON.stringify({ name: user.name, expires: user.expires }), 200, { 'Content-Type': 'application/json' });
    const upgrade = request.headers.get('Upgrade')?.toLowerCase() === 'websocket';
    if ((upgrade || !['GET', 'HEAD'].includes(request.method)) && request.headers.get('Origin') !== config.origin) {
      return response('Open this operation from the AgriVision dashboard.', 403);
    }
    const privateOrigin = env.AGRIVISION_ORIGIN;
    const localOrigin = 'http://127.0.0.1:8088';
    // Quick tunnels are an optional operator-run bridge. Never accept an origin
    // address from the incoming request or follow redirects with the origin key.
    if (!privateOrigin && (!/^https:\/\/[a-z0-9-]+\.trycloudflare\.com$/.test(env.ORIGIN_URL || '') ||
        !/^[A-Za-z0-9_-]{43,128}$/.test(env.ORIGIN_SECRET || ''))) {
      return response('The AgriVision backend is unavailable.', 503);
    }
    const target = new URL(privateOrigin ? localOrigin : env.ORIGIN_URL);
    target.pathname = url.pathname;
    target.search = url.search;
    const upstream = new Request(target, request);
    for (const name of ['Cookie', 'Authorization', 'Cf-Access-Jwt-Assertion', 'Cf-Access-Authenticated-User-Email',
      'X-AgriVision-Origin-Key', 'X-Forwarded-Host', 'Host']) upstream.headers.delete(name);
    if (!privateOrigin) upstream.headers.set('X-AgriVision-Origin-Key', env.ORIGIN_SECRET);
    if (request.headers.has('Origin')) upstream.headers.set('Origin', localOrigin);
    try {
      const outgoing = new Request(upstream, { redirect: 'manual' });
      const result = await (privateOrigin ? privateOrigin.fetch(outgoing) : fetch(outgoing));
      if (result.status === 101) return result;
      const secured = new Response(result.body, result);
      for (const [name, value] of Object.entries(headers)) secured.headers.set(name, value);
      secured.headers.delete('Set-Cookie');
      secured.headers.delete('X-AgriVision-Origin-Key');
      const location = secured.headers.get('Location');
      if (location?.startsWith(target.origin + '/')) secured.headers.set('Location', config.origin + location.slice(target.origin.length));
      return secured;
    } catch { return response('The AgriVision backend is unavailable.', 502); }
  },
};
