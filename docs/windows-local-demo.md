# AwaazLedger Windows and Android demo

The Windows laptop hosts the bundled browser UI and the sandbox API at `https://localhost:8443` through one FastAPI worker. The Android debug app uses the same API and SQLite database over USB. All payment records, case references, settlement batches, and fares are synthetic. The legacy app still has its separate launch commands. [Legacy and mobile sandbox setup](mobile-sandbox.md)

## Prepare the laptop

Use a Windows 11 checkout of the Issue #3 feature branch. Run the following from the repository root in Windows PowerShell. The first bootstrap needs network access to install or fetch dependencies. Node dependencies come from the lockfile through `npm ci`.

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\windows-demo.ps1 -Action Bootstrap -InstallMissing -TrustLocalCa
```

Bootstrap checks Python 3.12, Node 22, JDK 21, Android SDK Platform 35, Build Tools 34.0.0, and ADB. `-InstallMissing` enables installation through Windows Package Manager and Google’s SDK tools. Android SDK Manager may prompt for its licenses. Omit `-InstallMissing` to use already installed tools. Tesseract 5 with English data enables local screenshot and loan-document OCR. `-BrowserOnly` skips Android tool checks and the APK build.

If a newer Node.js installation prevents Windows Package Manager from installing Node 22, prepend the extracted Node 22 Windows ZIP directory to `PATH` for the current PowerShell session. Then run Bootstrap from that session. This allows both versions to stay installed.

Bootstrap generates fresh account codes on first use. The state path printed by bootstrap is under `%LOCALAPPDATA%\AwaazLedger\LocalDemo`, with a separate directory per checkout. It contains the sandbox database, a prepared web bundle, the venv, the APK and its printed SHA-256, and locally restricted certificate and log files. Repeated bootstrap preserves the provisioned codes and database. Stop the demo before rebuilding.

mkcert generates a development CA for this checkout. `-TrustLocalCa` explicitly imports its public certificate into the current Windows user’s trust store for the browser. If you already have a development certificate with DNS SAN `localhost`, pass its PEM certificate, private key, and public CA to Bootstrap as `-TlsCertificate`, `-TlsPrivateKey`, and `-TlsCaCertificate`. Keep the private key on the laptop. Only `tls\ca.pem` needs to reach the phone.

## Start, inspect, stop, and reset

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\windows-demo.ps1 -Action Start -ShowCodes
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\windows-demo.ps1 -Action Status
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\windows-demo.ps1 -Action Stop
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\windows-demo.ps1 -Action Reset
```

Open `https://localhost:8443` in the laptop browser. `Start` uses the files staged by Bootstrap and prints the backend log path. Add `-ShowCodes` only in a private interactive terminal. Status shows the verified HTTPS health and log path. Stop requests graceful shutdown from the managed worker. Reset requires a stopped worker and creates a timestamped SQLite backup under `backups` before clearing the sandbox database. The next start seeds fresh synthetic records with the same local access codes.

For a venue without internet, bootstrap, build the APK, set up both trust stores, and run all four workflows before leaving. At the venue, use Start with the prepared files. Without a key or network, tasks use deterministic planning and local tools. Use separate goals for each specialist when rehearsing offline. If the phone is unavailable, rehearse the same goals in the laptop browser.

## Groq and the laptop admin dashboard

Open [Sandbox Operations](https://localhost:8443/admin) on the laptop and sign in with the **Admin access code** shown by `Start -ShowCodes`. Existing installations get a separate admin code on the next start without rotating the mobile account codes. The dashboard refreshes every two seconds and reads the same sandbox SQLite file as the Android API. Select a task ID to see its events. The event filter surfaces fraud holds, permission denials, failures, retries, and approval decisions. Provider usage shows the latest 200 model calls, and the case queue shows pending cases and handoffs.

Groq is optional. Use an account on Groq’s Free plan and configure it in the ignored `backend/.env` file. Insert the actual key in your local editor. Existing `.env.groq.local` settings are still read when the corresponding settings are absent from `.env`. Process environment variables take precedence. [Groq free-plan rate limits](https://console.groq.com/docs/rate-limits)

```dotenv
GROQ_API_KEY=your_local_key
AI_PROVIDER=groq
AI_MODEL=openai/gpt-oss-20b
DEMO_MODE=true
```

Restart with the Windows launcher after adding or removing the file.

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\windows-demo.ps1 -Action Stop
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\windows-demo.ps1 -Action Start -ShowCodes
```

With Groq enabled, Ask Awaaz uses multilingual routing and structured function calls. One request can delegate to up to three eligible specialists. Each specialist keeps its own permission and approval checks, and the coordinating task links to its results. The backend executes tools and verifies records in SQLite. Provider prompts and credentials stay out of activity and dashboard logs. Enter synthetic goals only. [Groq model card](https://console.groq.com/docs/model/openai/gpt-oss-20b) · [Local function calling](https://console.groq.com/docs/tool-use/local-tool-calling)

Without a key, or when Groq is unavailable, tasks use the labeled deterministic workflow. The dashboard shows the reason and any provider usage already recorded. Invalid model actions stop without invoking a tool. A Groq-enabled end-to-end test is successful when the phone shows a sandbox receipt or verified result and the matching task shows Groq usage, tool calls, and verification on the dashboard.

To rehearse offline with the key file present, restart the sandbox from this PowerShell session.

```powershell
$env:AWAAZ_SANDBOX_OFFLINE = '1'
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\windows-demo.ps1 -Action Stop
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\windows-demo.ps1 -Action Start
```

To restore live Groq, stop the sandbox, run `Remove-Item Env:AWAAZ_SANDBOX_OFFLINE`, and start again.

Rebuild after changes to the Android or mobile UI. The debug APK builds at `frontend/android/app/build/outputs/apk/debug/app-debug.apk`. Bootstrap stages a copy at `%LOCALAPPDATA%\AwaazLedger\LocalDemo\<checkout>\artifacts\AwaazLedger-debug.apk` for `ConnectAndroid -InstallApk`.

## Loan and voice rehearsal

Grant both loan permissions in **Privacy**, then ask for a synthetic business loan of ₹200,000 over 24 months. Open the loan task and upload its **Demo Alpha income statement**. This sample prefills the application and qualifies for the demonstration terms. **Demo Beta** exercises the low-income eligibility case. The loan assistant accepts only the two bundled PNGs, and the upload screen shows whether the fields came from Tesseract or verified fixture data. Review the EMI, fee, and terms, check the consent box, and approve the simulated submission. Confirm a `DEMO-LOAN-` reference and a **Submitted** status in the app and laptop dashboard.

The microphone uses Android’s on-device recognizer where available. Choose a language and use the microphone after granting Android permission. If the device lacks the recognizer or required language data, type the goal or use the bundled audio examples. Android text-to-speech reads the task update where an offline voice is available.

## Connect the Android phone

1. Use a USB data cable, enable USB debugging on the test device, unlock the device, and accept the laptop’s authorization prompt. Confirm one authorized device with `adb devices -l`.
2. Copy `tls\ca.pem` from the bootstrap output to the test device, using a `.crt` extension if the settings picker requires it. Install the certificate as a CA in Android security settings. Use the public development certificate only. Leave certificate checks enabled.
3. Run the following while the laptop sandbox is running. If there are several ADB targets, supply `-Device <serial>`. ConnectAndroid uses the selected device for `adb reverse tcp:8443 tcp:8443`.

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\windows-demo.ps1 -Action ConnectAndroid -InstallApk
   ```

4. Open **AwaazLedger Sandbox** and use the laptop’s consumer code. After finishing a task on the phone, open the laptop admin dashboard and verify the new task, its tool events, and the matching case reference if it filed a case. Reconnect the USB mapping after disconnecting the cable or restarting the device.

| Symptom | Check |
| --- | --- |
| ADB shows no device or unauthorized | Replace a charge-only cable, unlock the phone, accept the authorization prompt, and confirm `adb devices -l`. Use the SDK’s ADB on PATH or set `ANDROID_HOME`. If the phone still shows `unauthorized` after approval, revoke USB debugging authorizations in Developer options, reconnect the unlocked phone, and approve the fresh RSA prompt. This clears the phone’s saved USB debugging approvals. |
| Phone cannot reach the sandbox | Run Status on the laptop, then `adb -s <serial> reverse --list`. Restart the USB mapping if needed. Use `Get-NetTCPConnection -LocalPort 8443 -State Listen` to check the loopback listener or identify an occupied port. Keep Windows Firewall enabled. This path needs no inbound LAN rule. |
| Browser or phone rejects TLS | Open `https://localhost:8443` on the laptop and check the certificate SAN and expiry. Verify the installed public CA matches Bootstrap’s file on each device. Keep the debug APK endpoint at `https://localhost:8443`. |
| Installing over an older APK fails | Compare the APKs’ debug signing keys. Use a fresh test device or explicitly remove the previous sandbox app before reinstalling. The Windows database stays on the laptop. |
| Android crashes before sign-in | Record time and reproduction steps. Capture logs with the command below. Compare the same APK on API 35, API 34, and the physical phone. If stock WebView also fails, record the affected emulator or WebView version separately. |

## Android diagnostics and acceptance

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\windows-demo.ps1 -Action CaptureAndroid -Device '<serial>'
```

CaptureAndroid records the SDK, OS, model, ABI, WebView provider and version, APK checksum, and full available ADB logcat buffers. The command stores the capture privately beneath the state directory. For launch testing, use a fresh emulator snapshot with hardware acceleration, wait for Android to finish booting, and record whether cold launch, repeated launch, and sign-in succeed. Compare a minimal stand-alone WebView if the bundled renderer crashes. Share excerpts after redacting device identifiers, tokens, and unrelated app details.

| Target | Proof needed | Status on 29 November 2026 |
| --- | --- | --- |
| API 35 clean accelerated emulator | Cold and repeat launch, successful sign-in, WebView version and log excerpt | Pending. This laptop had only the API 34 image and about 1 GiB free on the SDK drive. |
| API 34 clean accelerated emulator | Cold and repeat launch, successful HTTPS sign-in, WebView version and crash log | Passed with WHPX, Android 14 x86_64, and WebView 113.0.5672.136. The sign-in screen rendered on two cold launches and the crash buffer had no sandbox app entries. |
| Windows 11 and physical phone over USB | Cold launch, HTTPS sign-in, four workflows, approval and permission checks, and records visible in the browser | Passed on the Samsung SM-M066B with Android 17 (API 37), WebView 157.0.8103.50, and the user-installed public demo CA. The crash buffer had no sandbox app entries. Revoking saved debugging approvals and approving the fresh RSA prompt resolved the `unauthorized` state with Platform-Tools 37.0.3. |
| Previous PR #2 software-only emulator | APK installed and launcher started on API 35. WebView 124 crashed on first launch. Android system processes stopped responding on retry. | Historical, before native sign-in |

The API 34 emulator used the Windows demo’s verified `https://localhost:8443` endpoint over `adb reverse`. Consumer sign-in, the ₹2,000 payment dispute, transaction permission revocation, pause and resume at the fare approval, and explicit approval of the ₹645 sandbox booking all passed. Merchant sign-in showed the ₹250 discrepancy and a pending case. A separate HTTPS session on the laptop retrieved the emulator’s receipts and backend events from the same sandbox database. Stopping the laptop backend produced a connection error in Tasks. After restarting it, Retry loaded the same merchant task. Backend pytest covers worker retry and exhaustion with a synthetic tool failure.

The Windows build used Python 3.12.10, Node 22.23.5, JDK 21.0.13.1, SDK Platform 35, and Build Tools 34.0.0. Backend pytest passed 162 tests. Both frontend builds passed, and Playwright passed nine checks with one duplicate viewport check skipped. The Windows HTTPS lifecycle smoke, `assembleDebug`, and `apksigner verify` passed. The debug APK SHA-256 was `C82FFC2E43B22BDF818A90CFE8AD49AF849449E49AE17A889A3015E43E0097E0`.

On the phone, test the three-minute walkthrough below, then pause and resume a task around approval and stop and restart the laptop backend. Confirm the earlier receipt survives in Tasks. Capture the backend-generated activity for permission denial and any failure or retry. Use a controlled synthetic failure in a test fixture for retry evidence. Device acceptance depends on observed API behavior and receipts after sign-in.

### Final build verification on 29 November 2026

- Live `openai/gpt-oss-20b` checks covered a Hindi payment dispute, Hinglish travel booking, Marathi settlement reconciliation, and an English business loan. The live loan used local OCR, explicit consent and approval, and verified a submitted sandbox receipt. An observed Groq 429 selected the labeled deterministic fallback.
- The Samsung SM-M066B with Android 17 and WebView 157.0.8103.50 cold-launched and signed in over USB HTTPS. The app showed the payment dispute handoff, a verified bus booking after pause, resume and explicit approval, a ₹250 settlement discrepancy with a case reference, and a verified synthetic loan after local OCR and explicit approval. The already open Windows Chrome admin page picked up the loan reference. The phone reported an on-device recognizer and accepted an Android TTS request. Spoken transcription accuracy requires a manual microphone check.
- The backend suite passed 188 tests in an isolated checkout. Both frontend builds passed. Playwright passed 15 checks with one intentionally skipped duplicate at 360×800 and 412×915. Android `assembleDebug` and APK signature verification passed. The rebuilt APK SHA-256 was `673E0E543A9F83A10DD359EDD8A6722F28C2C4A30FCD83BC86A586A5C6B19A4D`.

## Three-minute walkthrough

| Time | Action and observed evidence |
| --- | --- |
| 0:00–0:40 | Sign in as Consumer with demo permissions ready. Ask to resolve the ₹2,000 failed payment and book a Pune–Mumbai bus tomorrow under ₹800. Open the two delegated tasks. |
| 0:40–1:10 | Show the pending payment case and review handoff. Review the exact bus fare, approve, and show the verified booking receipt. |
| 1:10–1:55 | Ask for the ₹200,000 business loan. Upload Demo Alpha, review the prefilled draft and EMI, approve simulated submission, and show its reference. |
| 1:55–2:30 | Sign in as Merchant with settlement and case permissions ready. Ask to reconcile yesterday’s payments and file a case if the totals differ. Show the ₹250 discrepancy and case receipt. |
| 2:30–3:00 | Open Sandbox Operations on the laptop and show the phone’s tasks, sandbox records, measured provider usage, and redacted activity. |

## Automated Windows smoke

From a fresh disposable checkout, use Python 3.12, Node 22, and OpenSSL to run the hosted Windows check locally. This test uses synthetic accounts and a temporary CA that it supplies directly to its HTTPS client.

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\test-windows-demo.ps1 -OpenSsl 'C:\Program Files\Git\usr\bin\openssl.exe'
```

The check exercises the Windows bootstrap, code stability, occupied-port and duplicate-start behavior, certificate rejection, task persistence, shutdown, and backup/reset isolation. It uses the browser-only bundle. The separate phone matrix records native execution.
