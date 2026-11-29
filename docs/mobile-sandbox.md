# AwaazLedger 2.0 mobile sandbox

The mobile sandbox runs on its own FastAPI application and SQLite file. The existing WhatsApp simulator, Voice Call, Escalations, Tracker, and Metrics continue to use the original app and frontend entry point. The mobile app uses an original interface with sandbox-only records.

## Run locally

For the Windows 11 laptop and USB-connected Android demo, use the Windows launcher and evidence checklist. [Windows local demo runbook](windows-local-demo.md)

Use Python 3.12, Node 20 or later, and Tesseract 5 with its English data for screenshot OCR. From the repository root, install the locked frontend dependencies and Python requirements.

```sh
python -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.txt
npm --prefix frontend ci
```

Generate a unique access code for each demo account and print it in your local terminal. Provision the optional `CONSUMER2` and `MERCHANT2` accounts the same way to demonstrate account boundaries.

```sh
export AWAAZ_SANDBOX_CONSUMER_CODE="$(.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export AWAAZ_SANDBOX_MERCHANT_CODE="$(.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(32))')"
printf 'Consumer code %s\nMerchant code %s\n' "$AWAAZ_SANDBOX_CONSUMER_CODE" "$AWAAZ_SANDBOX_MERCHANT_CODE"
export AWAAZ_SANDBOX_PYTHON="$PWD/.venv/bin/python"
export AWAAZ_SANDBOX_DB="$PWD/backend/awaaz-mobile.sqlite3"
./scripts/run_mobile_backend.sh
```

Run `npm --prefix frontend run dev:mobile` in a second terminal and open `http://127.0.0.1:5173`. Use the matching account and code. These local credentials are for the sandbox installation. Keep codes, TLS private keys, and the database out of screenshots and version control.

For the separate legacy mode, stop the mobile Vite process and use `./scripts/run_backend.sh` and `npm --prefix frontend run dev`. The legacy README lists its simulator routes and sample inputs.

## Architecture and safety decision

Issue #1 starts from `826772a2d37bf37485d17e3e2acea0498c73bf14`. The backend baseline passed 143 tests against fresh SQLite data and the legacy TypeScript/Vite build passed. The legacy UI enters through `frontend/src/App.tsx`. Its FastAPI routes load `AgentOrchestrator` for dispute actions, use shared user and transaction models, and write dispute, action, consent, and audit rows. The mobile UI enters through `frontend/mobile/index.html`. The mobile API and durable runner are in `backend/app/sandbox_main.py` and `backend/app/sandbox/`.

The legacy demo can auto-create consent, has permissive key and CORS defaults, and can show frontend fallback results. Its full dispute runner can also simulate bridge credits. Those behaviors stay in the separate legacy application. The sandbox reuses reconciliation, risk, policy, and mock provider code through a gated path. An additive dispatcher method stores only local case and handoff rows. The bundled voice samples use the existing mock transcriber with live calls disabled. Mobile requests have explicit errors when the sandbox API is unavailable.

```mermaid
flowchart TD
    UI[Mobile sandbox] --> API[Authenticated sandbox API]
    API --> Master[Master goal routing]
    Master <-->|Synthetic goal and redacted observations| Groq[Optional Groq function calls]
    Master --> DB[(Sandbox SQLite)]
    DB --> Worker[Durable specialist runner]
    Worker --> Gate[Account role, scope, session, and task checks]
    Gate --> Payment[Payment reconciliation and risk]
    Gate --> Travel[Sandbox inventory and booking]
    Gate --> Merchant[Merchant settlement comparison]
    Gate --> Loan[Synthetic loan catalog and local OCR]
    Gate --> Support[Sandbox case dispatcher]
    Approval[Exact quote approval] --> Gate
    Consent[Approval bound to reviewed loan terms] --> Loan
    Payment --> DB
    Travel --> DB
    Merchant --> DB
    Loan --> DB
    Support --> DB
    DB --> Events[Redacted events and verified receipts]
    Events --> UI
    Events --> Admin[Separate authenticated operations dashboard]
    Legacy[Legacy frontend] --> LegacyAPI[Separate legacy API and database]
```

**API contract.** Routes under `/api/v1/sandbox` use bearer sessions issued by `POST /session`. `GET /permissions`, `PUT /permissions`, and `PUT /pause` expose account-level controls. `POST /tasks` takes goal text, a language, and a client idempotency key, with an optional sandbox transaction or screenshot evidence reference. `GET /tasks` and `GET /tasks/{id}` return snapshots. Task controls, clarification, and approval use task subroutes. `GET /activity?after={cursor}` returns account-scoped backend events, optionally filtered by an owned task. `POST /evidence` accepts a PNG or JPEG, and `POST /voice` loads an explicitly selected bundled voice sample.

Groq can create a coordinating task with links to up to three specialist tasks owned by the same account. Each child retains its own checkpoint, permissions, and approval. The loan subroutes under `/tasks/{id}/loan` handle catalog selection, a synthetic document, review, and a separate approval challenge. Approval is tied to the exact draft revision and verified against the stored application. The operations UI uses a separate admin bearer session. It receives allowlisted event fields and measured API and model usage.

**Durability and control.** Accounts have separate consumer and merchant scopes. A task or direct tool call uses an active session and grant, with account grants expiring after 30 minutes. Tasks retain their plan, checkpoint, bounded retry state, and redacted events across restarts. SQLite serializes the next tool with a pause, revocation, or write. A pause or revocation applies before subsequent calls, including after a worker restart. Approved booking arguments expire after five minutes and are bound to the account, task, session, quote, fare, operator, boarding location, and demo passenger. A changed or expired quote requires a new approval. Local side effects, deduplication, and activity are committed together. A side effect recorded before a later verification failure is shown with verification pending.

**Data boundary.** The sandbox registry serves synthetic transactions, case references, fares, bookings, and settlement batches from the sandbox database. Without a Groq key the parser runs locally. When enabled, Groq receives the synthetic goal with local reference numbers masked and redacted tool observations. Screenshots and raw OCR stay local. Local OCR retains typed amount and hashed reference fields. Activity contains redacted inputs and allowlisted tool results. Screenshot bytes, raw OCR text, and free-form goal text are discarded. Session tokens are stored as digests on the server and held in browser memory. Keep the web server on loopback and use local HTTPS for the Android app. All receipts are simulated. Any timing or test-count claim should cite the run that produced it.

## Android debug package

Use JDK 21, Android SDK Platform 35, Build Tools 34.0.0, and `adb`. Set `ANDROID_HOME` to the SDK path. Build the bundled WebView and native wrapper from the repository root.

```sh
VITE_SANDBOX_API_URL=https://localhost:8443 npm --prefix frontend run build:mobile
npm --prefix frontend run android:sync
(cd frontend/android && ./gradlew assembleDebug)
adb install -r frontend/android/app/build/outputs/apk/debug/app-debug.apk
```

Create a local development certificate for `localhost` with mkcert. Copy its public CA certificate to your Android emulator or device and install it as a CA certificate from Android’s security settings. The debug build trusts a user CA for the `localhost` domain and requires HTTPS. Start the sandbox from the same terminal as the account provisioning commands.

```sh
tls_dir="$(mktemp -d)"
mkcert -cert-file "$tls_dir/localhost.pem" -key-file "$tls_dir/localhost-key.pem" localhost
adb push "$(mkcert -CAROOT)/rootCA.pem" /sdcard/Download/awaaz-local-ca.crt
export AWAAZ_SANDBOX_TLS_CERT="$tls_dir/localhost.pem"
export AWAAZ_SANDBOX_TLS_KEY="$tls_dir/localhost-key.pem"
./scripts/run_mobile_backend.sh
```

In a second terminal, run `adb reverse tcp:8443 tcp:8443`, then launch **AwaazLedger Sandbox** and sign in. Build and device-test status belong in the PR. The browser tests at Android viewport sizes are a separate verification step.

## Three-minute judge walkthrough

| Time | Action | Evidence to show |
|---|---|---|
| 0:00–0:20 | Sign in as Consumer. Open Privacy and grant transaction read, travel read and booking, and sandbox case filing. | Permissions show their expiry. |
| 0:20–0:55 | Ask “Resolve my ₹2,000 failed payment”. | CBS, NPCI, and ledger events. Pending case and queued handoff receipts. Reversal status remains unrecorded. |
| 0:55–1:30 | From Bus Travel, ask “Find a Pune–Mumbai bus tomorrow under ₹800”. Review the fare and approve the sandbox booking. | Two available options, the approval pause, and the verified sandbox booking receipt. |
| 1:30–1:55 | Revoke transaction read and repeat the payment goal. | The task is blocked and the timeline shows the denied tool gate. |
| 1:55–2:35 | Sign out, sign in as Merchant, grant settlement read and case filing, and ask “Yesterday’s settlements don’t match payments”. | ₹2,050 in payments, ₹1,800 in batches, and a ₹250 discrepancy. The stored case is pending. |
| 2:35–3:00 | Open Agent Activity and Privacy. | Redacted backend events and permission controls. |

Capture the mobile viewport, one redacted event detail, the travel approval, the three receipts, and the revocation denial. Prepare the synthetic screenshot used in the tests to show instruction refusal if time allows. Use the demo accounts and hide the local terminal while recording.

## Verification commands

Run the backend suite against a disposable database and use a disposable checkout if you want to preserve the legacy learning-memory fixture verbatim.

```sh
test_db="$(mktemp -d)/test.sqlite3"
(cd backend && DATABASE_URL="sqlite:///$test_db" DEMO_MODE=true \
  ENABLE_EVOLUTION_LIVE=false ENABLE_SARVAM_REAL=false ENABLE_OCR_REAL=false \
  ../.venv/bin/python -m pytest tests -q)
npm --prefix frontend run build
npm --prefix frontend run build:mobile
npm --prefix frontend exec -- playwright install chromium
AWAAZ_SANDBOX_PYTHON="$PWD/.venv/bin/python" npm --prefix frontend run test:mobile
```

The browser suite starts its own loopback sandbox API, isolated SQLite data, and both frontend modes. Set `AWAAZ_TEST_CHROMIUM` to use an installed Chromium. Stop any running local demo servers before running the browser suite. Install Tesseract before running it so the screenshot test exercises OCR. The mobile goal parser supports bounded sandbox workflows, and native camera scanning depends on the WebView’s QR capability. The scanner also includes a bundled preview path.
