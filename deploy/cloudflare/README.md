# AgriVision Auth0 gateway

The [hosted dashboard](https://agrivision-pro.pages.dev/) serves the same React application as the field station. The Pages Worker authenticates HTML, static assets, API requests and WebSocket upgrades. Auth0 Universal Login offers username/password, Google and registered passkeys. The Worker uses authorization code flow with S256 PKCE, signed identity tokens and an encrypted, HttpOnly cookie referencing a KV session lasting at most one hour. Sign-out deletes that session.

## Run a provisioned field station

The Mac runs the FastAPI services and the computer vision models. It opens an outbound encrypted WebSocket to the Pages gateway. A private Durable Object connects requests to the station. The browser never receives the station key. The relay and connector each check the routes in `station/routes.js`. Aircraft commands, changing camera sources, changing device connections and uploading a mission to a controller require a local operator.

From the repository root, install the [local app](../../README.md#run-locally) and run `npm ci --prefix deploy/cloudflare` once. Store the operator's 64-character origin key in `~/Library/Application Support/AgriVision Pro/pages-origin.key`, readable only by the operator. Run one connector at a time.

```bash
python3.11 start.py --cloud
```

If both APIs are already running on ports 8000 and 8001, run just `npm run station --prefix deploy/cloudflare`. Use `npm run station:check --prefix deploy/cloudflare` from a second terminal to verify both APIs through the private relay. This checks service availability without opening a camera or sending commands. A ready telemetry API may have no connected aircraft.

Keep the station awake and online. It reconnects after network outages. Closing the launcher stops its connector. While the station is offline the hosted dashboard and sign-in stay online, and live requests report the outage. All signed-in users share the same workspace, reports, and available streams. Review access before collecting customer data.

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
| `FIELD_STATION` | Durable Object binding to the private `FieldStation` class in `agrivision-pro-station` |
| `AGRIVISION_ORIGIN` | Optional alternative private origin Worker service binding |
| `ORIGIN_URL` | For a temporary bridge only, the exact HTTPS Quick Tunnel origin without a trailing slash |
| `ORIGIN_SECRET` | Random 48-byte unpadded base64url secret shared by Pages and the station key file |

## Publish from the repository root

Copy `production/wrangler.example.toml` to `production/wrangler.toml` in this directory and fill in the issuer, client ID and KV namespace ID. Keep the three secrets in Pages secrets, outside this file and Git. Set up the Production environment only and configure Pages to fail closed. Deploy the relay first when provisioning or updating station code.

```bash
npm ci --prefix deploy/cloudflare
npm test --prefix deploy/cloudflare
REACT_APP_SAME_ORIGIN=1 GENERATE_SOURCEMAP=false npm run build --prefix dashboard
npm run deploy:station --prefix deploy/cloudflare
npm run deploy --prefix deploy/cloudflare
```

Verify a signed-out request to `/auth/me` gets 401, then sign in and open Live Inspection. The station status check only reports readiness and requires the operator credential. Passkey verification needs an enrolled authenticator. Use dedicated Google OAuth credentials before commercial use.

## Temporary operator bridge

Use a private service binding for a stable deployment. To test the local services through a temporary tunnel, build the dashboard with `REACT_APP_SAME_ORIGIN=1 GENERATE_SOURCEMAP=false npm run build --prefix dashboard`. Start the Python APIs on loopback and run Caddy from the repository root with `caddy run --config deploy/cloudflare/Origin.Caddyfile --adapter caddyfile` after supplying the separate origin secret through the environment. The default vision and MAVLink ports are 8001 and 8000. Override with `IMAGE_PORT` and `MAVLINK_PORT` as needed.

Verify that an unauthenticated request to port 8088 returns 403. Only point the tunnel at this protected listener. The Worker accepts a single configured HTTPS host below `trycloudflare.com`. It drops browser credentials and injects the origin key on the upstream request. Quick Tunnel addresses change when restarted. Update the Pages configuration after each change and keep the laptop, Caddy, tunnel and APIs running. Turn on the Pages fail-closed setting. The bridge keeps camera source selection, MAVLink device connection changes and flight commands local. Signed-in viewers can inspect the connected streams, plan surveys and access the shared workspace.

## Provider documentation

- [Auth0 passkeys](https://auth0.com/docs/authenticate/database-connections/passkeys)
- [Auth0 authorization code with PKCE](https://auth0.com/docs/get-started/authentication-and-authorization-flow/authorization-code-flow-with-pkce)
- [Cloudflare Pages advanced mode](https://developers.cloudflare.com/pages/functions/advanced-mode/)

## Created account resources

The dedicated Auth0 database connection is `AgriVision-Users`. Passwords and passkeys are enabled. The test accounts use reserved email addresses with no email recovery. Never commit account credentials, station keys, session cookies or provider tokens.
