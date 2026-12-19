# AgriVision Auth0 gateway

The Pages Worker authenticates the dashboard, both APIs and WebSocket upgrades. Auth0 Universal Login offers the database connection, Google and passkeys configured for this application. The Worker uses authorization code flow with S256 PKCE, signed identity tokens and an encrypted, HttpOnly cookie referencing a one-hour KV session. Sign-out revokes that session. The upstream can be a private service binding or an operator-run HTTPS bridge.

## Account configuration

Create a Regular Web Application in the intended Auth0 tenant. Set its callback URL to `https://agrivision-pro.pages.dev/auth/callback` and its allowed logout URL to `https://agrivision-pro.pages.dev/login`. Use RS256 identity tokens. Enable a dedicated AgriVision database connection with username sign-in and password authentication. Enable passkeys and Google for that application using the Auth0 connection settings.

Create the requested test users `amani` and `kazemkhani` with display names امانی and کاظم‌خانی. Generate unique random passwords when the accounts are created and deliver them privately. If the selected connection requires email identifiers, use reserved `.invalid` addresses for these test accounts and keep email verification false. Recovery email requires real addresses. These accounts use the same application access as other signed-in users.

## Cloudflare configuration

The gateway requires these bindings and settings in the Pages production environment.

| Setting | Value |
| --- | --- |
| `PUBLIC_ORIGIN` | `https://agrivision-pro.pages.dev` |
| `AUTH0_ISSUER` | The tenant's HTTPS issuer URL with a trailing slash |
| `AUTH0_CLIENT_ID` | Regular Web Application client ID |
| `AUTH0_CLIENT_SECRET` | Store as a Cloudflare secret |
| `SESSION_SECRET` | Store a random 32-byte base64url value as a Cloudflare secret |
| `AUTH_SESSIONS` | Dedicated Cloudflare KV namespace |
| `AGRIVISION_ORIGIN` | Preferred private origin Worker service binding |
| `ORIGIN_URL` | For a temporary bridge only, the exact HTTPS Quick Tunnel origin without a trailing slash |
| `ORIGIN_SECRET` | For a bridge only, the same random 48-byte base64url secret in both the Pages secrets and the local Caddy environment |

Keep the origin private and route it to the local gateway on port 8088. The origin gateway must serve the actual React build and proxy the image and MAVLink APIs, including their WebSockets. Production API credentials belong in Cloudflare secrets. Keep runtime configuration and credentials outside Git.

Build the existing dashboard with `REACT_APP_SAME_ORIGIN=1`. Bundle `worker.js` with Wrangler or esbuild into the Pages build's `_worker.js`, and include `_routes.json` with `{"version":1,"include":["/*"],"exclude":[]}`. All requests must traverse the Worker. Set the Pages KV and private service bindings before publication.

Run `npm ci` and `npm test` in this directory. `npm run check` verifies Worker bundling without publishing. `npm run deploy` publishes the assembled `pages/` directory after account settings and the private origin have been configured. The gateway returns 503 when authentication or origin configuration is missing.

## Temporary operator bridge

Use a private service binding for a stable deployment. To test the local services through a temporary tunnel, build the dashboard with `REACT_APP_SAME_ORIGIN=1 GENERATE_SOURCEMAP=false npm run build --prefix dashboard`. Start the Python APIs on loopback and run Caddy from the repository root with `caddy run --config deploy/cloudflare/Origin.Caddyfile --adapter caddyfile` after supplying the separate origin secret through the environment. The default vision and MAVLink ports are 8001 and 8000. Override with `IMAGE_PORT` and `MAVLINK_PORT` as needed.

Verify that an unauthenticated request to port 8088 returns 403. Only point the tunnel at this protected listener. The Worker accepts a single configured HTTPS host below `trycloudflare.com`. It drops browser credentials and injects the origin key on the upstream request. Quick Tunnel addresses change when restarted. Update the Pages configuration after each change and keep the laptop, Caddy, tunnel and APIs running. Turn on the Pages fail-closed setting. The bridge keeps camera source selection, MAVLink device connection changes and flight commands local. Signed-in viewers can inspect the connected streams, plan surveys and access the shared workspace.

## Provider documentation

- [Auth0 passkeys](https://auth0.com/docs/authenticate/database-connections/passkeys)
- [Auth0 authorization code with PKCE](https://auth0.com/docs/get-started/authentication-and-authorization-flow/authorization-code-flow-with-pkce)
- [Cloudflare Pages advanced mode](https://developers.cloudflare.com/pages/functions/advanced-mode/)

## Created account resources

The existing Auth0 tenant is `dev-q6fwya1visjvn2ik` in the US region. The AgriVision Regular Web Application client ID is `nz6FqryxIY6OqnZeK0Ti7UscCYeJBmtp`. The dedicated database connection is `AgriVision-Users` (`con_awwciPNv68oZ4juA`). Passkey and password methods are active on that connection. The production callback, logout and application login URLs above were saved. App secrets and test-user passwords still require account-side configuration before publication can be verified.
