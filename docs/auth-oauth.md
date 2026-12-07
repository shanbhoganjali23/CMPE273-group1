# Google sign-in (OAuth / OpenID Connect)

The dashboard supports **Sign in with Google**. Any verified **@sjsu.edu** Google Workspace account can sign in.
Emails listed in `AGENTMESH_APPROVER_EMAILS` become **approvers** (they can approve recovery actions and run
simulations); every other allowed account is a **viewer** (read-only).

Google only proves *who* the user is. The control service then issues the same HMAC-signed session token it issues
for password login, so roles, approvals and every API check are unchanged.

## Decisions (December 2026)

| Topic | Decision | How to change it |
|---|---|---|
| Provider | Google (SJSU email is Google Workspace) | Add another provider beside `GoogleSignIn` in `services/control/app/oauth.py` |
| Who may sign in | All verified `@sjsu.edu` Google Workspace accounts | `AGENTMESH_ALLOWED_EMAIL_DOMAINS` (comma list; `*` = any verified Google account) |
| Approvers | Team members listed by email | `AGENTMESH_APPROVER_EMAILS` (comma list) |
| Viewers | Every other allowed account | n/a |
| Password login | Kept for local dev, unit/e2e tests and `evaluation/run_evaluation.py` | `AGENTMESH_PASSWORD_LOGIN=false` turns it off (recommended on Azure once Google works) |

## How it works

```
Browser ── GET /api/auth/google/start ──▶ control: random state + nonce, signed short-lived cookie (HttpOnly, SameSite=Lax)
        ◀── 302 to accounts.google.com (scope openid email profile, hd=sjsu.edu hint)
User signs in at Google
Browser ── GET /api/auth/google/callback?code&state ──▶ control:
        1. cookie signature + expiry + state must match            (CSRF protection)
        2. code exchanged with Google server-side (client secret never reaches the browser)
        3. ID token claims: issuer = Google, audience = our client id, not expired, nonce matches (replay protection)
        4. email validator (below)
        5. session token issued
        ◀── 302 /login#token=…   (URL fragment: never sent to a server or written to access logs; the page removes it)
Dashboard calls GET /api/auth/me with the token to learn the user's name and role.
```

### Email validator (`EmailPolicy` in `oauth.py`)

An account is accepted only if **all** of these hold:

1. The address is well-formed (one `@`, valid local part ≤ 64 chars, valid domain, ≤ 254 chars). It is lower-cased and trimmed.
2. Google reports `email_verified = true`.
3. The domain is in `AGENTMESH_ALLOWED_EMAIL_DOMAINS` (exact match, so `sjsu.edu.evil.com` is refused).
4. For organisation domains the Google hosted-domain claim `hd` equals the email domain. This proves the account is an
   SJSU Google Workspace account, not a personal Google account that registered an @sjsu.edu address.

The role is then `approver` if the email is in `AGENTMESH_APPROVER_EMAILS`, otherwise `viewer`.

Refusals return to `/login?error=<code>`, and the page shows a message: `domain_not_allowed`, `not_organization_account`,
`email_not_verified`, `invalid_email`, `state_mismatch`, `access_denied` (user pressed Cancel), `google_error`,
`not_configured`.

## One-time setup: register the Google OAuth client (about 10 minutes)

1. Open <https://console.cloud.google.com/>, sign in, and create a project (for example `agentmesh`).
2. **APIs & Services → OAuth consent screen**: user type **External**, app name `AgentMesh`, your support email,
   scopes `openid`, `email` and `profile` only. Add your team as test users while the app is in *Testing*, or press
   **Publish app**. These basic scopes do not need Google verification.
3. **APIs & Services → Credentials → Create credentials → OAuth client ID** → type **Web application**.
4. **Authorized redirect URIs**: add
   - `http://localhost:8080/api/auth/google/callback` (local)
   - `https://<your-azure-web-fqdn>/api/auth/google/callback` (Azure, when deployed)
5. Copy the **Client ID** and **Client secret**.

## Configure

Local (`.env`, git-ignored):

```
AGENTMESH_GOOGLE_CLIENT_ID=<client id>
AGENTMESH_GOOGLE_CLIENT_SECRET=<client secret>
AGENTMESH_OAUTH_REDIRECT_URL=http://localhost:8080/api/auth/google/callback
AGENTMESH_ALLOWED_EMAIL_DOMAINS=sjsu.edu
AGENTMESH_APPROVER_EMAILS=anjali.shanbhog@sjsu.edu,shruthi.katta@sjsu.edu,supritha.mallaradhya@sjsu.edu,samarth.m@sjsu.edu
AGENTMESH_PASSWORD_LOGIN=true
```

Then `docker compose up -d --build control-service web` and open <http://localhost:8080>.

Azure (not wired yet): store the client secret in Key Vault, add the six variables to the `control-service` entry in
`infra/azure/main.bicep`, set `AGENTMESH_OAUTH_REDIRECT_URL` to the public `web` URL, and redeploy.

## Test

Automated: `python -m pytest tests/unit/control -q` (email validator, state and nonce, ID-token claims, token issue)
and `cd frontend && npm test` (login page).

Manual:

| Case | Expected |
|---|---|
| SJSU account in the approver list | Signed in as approver; Approve and simulations enabled |
| Other SJSU account | Signed in as viewer; Approve refused (403) |
| Personal Gmail account | "Only @sjsu.edu Google accounts can sign in." |
| Press Cancel at Google | "Google sign-in was cancelled." |
| Client id/secret empty | Only the password form is shown |
| `AGENTMESH_PASSWORD_LOGIN=false` | Only the Google button; `POST /api/auth/login` returns 403 |

SJSU's Google Workspace administrators can block third-party apps. If SJSU accounts get an "access blocked" or
"admin approval required" page at Google, the app needs SJSU IT approval, or the team can switch providers.
