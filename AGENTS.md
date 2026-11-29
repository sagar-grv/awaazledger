# Codex guidance — AwaazLedger hackathon local demo

## Mission and source of truth
- Work on `sagar-grv/awaazledger` and follow the GitHub issue titled **Hackathon-ready Windows laptop + Android demo, autonomous agents and admin console**.
- This branch starts from open PR #2 (`codex/awaazledger-2-goal-orchestrator`), **not** from `main`. Preserve its existing mobile sandbox, tests, isolated SQLite database, policy engine, and legacy web app.
- First read `docs/mobile-sandbox.md`, `scripts/run_mobile_backend.sh`, `backend/app/sandbox_main.py`, `backend/app/sandbox/`, `frontend/mobile/`, `frontend/android/`, and `frontend/capacitor.config.json`.
- Do not merge PR #2, change production integrations, or deploy during this task.

## Delivery order
1. Reproduce and diagnose the Android WebView crash with logs; test a clean emulator and a real device if accessible.
2. Make a **Windows 11 / PowerShell one-command local demo** with dependency checks, secure local account-code generation, a separate SQLite file, health check, logs, clean stop, and optional reset of only sandbox fixtures.
3. Connect the Android APK to the laptop using `adb reverse tcp:8443 tcp:8443` and local HTTPS for the `localhost` development certificate. Ensure real device + emulator flows can sign in and call the sandbox API; do not silently use an insecure HTTP fallback or bind unauthenticated services to 0.0.0.0.
4. Run payment dispute, bus booking, merchant settlement, permission revoke/deny, pause/resume, and failure/retry scenarios end-to-end on Android; preserve backend-generated event trace.
5. Add the multi-domain master AI planner (Groq via backend-only key if configured) while keeping typed tool schemas, account-scoped permission gates, user approval for high-impact actions, idempotency, bounded retries, and deterministic offline fallback. Check the actual model ID before selecting it; never presume free-tier uptime.
6. Add a sandbox-only **loan application assistant** with synthetic products and sample documents, user-controlled uploads, document extraction, guided form prefilling and explicit consent/approval before sandbox submission. It may not submit a real lender application, access Paytm private data, or claim loan approval.
7. Build a separate role-restricted admin/operations view with task/event summaries, agent health, failed/blocked actions, approvals, fraud flags and redacted audit data. No consumer access to admin data.
8. Polish the **original, Paytm-inspired concept UI** for mobile accessibility: preserve prominent Scan & Pay, place an unobtrusive Ask Awaaz entry, prevent overlapping controls, clearly label sandbox data and unaffiliated concept status.
9. Produce a Windows hackathon runbook, exact launch/stop/reset commands, troubleshooting (USB debugging, adb authorization, CA cert, firewall, WebView), demo fixtures, a three-minute judge script and a no-network contingency plan.

## Security, costs and quality gates
- Always use **simulated financial, travel, merchant and loan records**; never real money or actual Paytm API access.
- Never ask for/store UPI PINs, OTPs, passwords, real ID documents or financial credentials. Do not commit API keys, tokens, TLS private keys, seeded access codes, session data, or SQLite database files.
- `GROQ_API_KEY` is optional; absence/outage must preserve the existing testable deterministic sandbox behavior and must not be misrepresented as a live LLM execution.
- Require documented explicit approval for travel booking and loan submission; keep sensitive tools gated, log redacted decisions and refusal reasons.
- Build and run backend pytest, frontend TypeScript/Vite, Playwright mobile checks and Android assembleDebug. Record exact passes/failures, SDK/WebView versions, device details, and known gaps. Do not report success from a build/install alone.
- Prefer small reviewable commits/PRs over a broad replacement. Add new tests for every security-sensitive pathway. Use Windows-compatible scripts, avoid external paid services.
- Definition of done: physical Android device launches without crash, can sign in over laptop-served HTTPS, executes the sandbox scenarios, and admin web UI reflects backend events; otherwise explicitly record the unresolved blocker.

## Recommended user experience
User says a goal in Hindi, Marathi or English → master interprets/routs → specialist plans and invokes authorized tools → user confirms only consequential action → tool result verified → user and judges see the true backend activity. Do not fake tool execution with a UI animation.
