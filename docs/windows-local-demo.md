# AwaazLedger Windows and Android demo

The Windows laptop hosts the bundled browser UI and the sandbox API at `https://localhost:8443` through one FastAPI worker. The Android debug app uses the same API and SQLite database over USB. All payment records, case references, settlement batches, and fares are synthetic. The legacy app still has its separate launch commands. [Legacy and mobile sandbox setup](mobile-sandbox.md)

## Prepare the laptop

Use a Windows 11 checkout of the Issue #3 feature branch. Run the following from the repository root in Windows PowerShell. The first bootstrap needs network access to install or fetch dependencies. Node dependencies come from the lockfile through `npm ci`.

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\windows-demo.ps1 -Action Bootstrap -InstallMissing -TrustLocalCa
```

Bootstrap checks Python 3.12, Node 22, JDK 21, Android SDK Platform 35, Build Tools 34.0.0, and ADB. `-InstallMissing` enables installation through Windows Package Manager and Google’s SDK tools. Android SDK Manager may prompt for its licenses. Omit `-InstallMissing` to use already installed tools. Tesseract 5 with English data is optional and enables local screenshot OCR. `-BrowserOnly` skips Android tool checks and the APK build.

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

For a venue without internet, bootstrap, build the APK, set up both trust stores, and run the three goals before leaving. At the venue, use Start with the prepared files. The app uses deterministic planning and local tools. If the phone is unavailable, rehearse the same goals in the laptop browser.

## Connect the Android phone

1. Use a USB data cable, enable USB debugging on the test device, unlock the device, and accept the laptop’s authorization prompt. Confirm one authorized device with `adb devices -l`.
2. Copy `tls\ca.pem` from the bootstrap output to the test device, using a `.crt` extension if the settings picker requires it. Install the certificate as a CA in Android security settings. Use the public development certificate only. Leave certificate checks enabled.
3. Run the following while the laptop sandbox is running. If there are several ADB targets, supply `-Device <serial>`. ConnectAndroid uses the selected device for `adb reverse tcp:8443 tcp:8443`.

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\windows-demo.ps1 -Action ConnectAndroid -InstallApk
   ```

4. Open **AwaazLedger Sandbox** and use the laptop’s consumer code. After finishing a task on the phone, sign in with the same account in the laptop browser and reopen Tasks. Verify the same case or booking reference. Reconnect the USB mapping after disconnecting the cable or restarting the device.

| Symptom | Check |
| --- | --- |
| ADB shows no device or unauthorized | Replace a charge-only cable, unlock the phone, accept the authorization prompt, and confirm `adb devices -l`. Use the SDK’s ADB on PATH or set `ANDROID_HOME`. |
| Phone cannot reach the sandbox | Run Status on the laptop, then `adb -s <serial> reverse --list`. Restart the USB mapping if needed. Use `Get-NetTCPConnection -LocalPort 8443 -State Listen` to check the loopback listener or identify an occupied port. Keep Windows Firewall enabled. This path needs no inbound LAN rule. |
| Browser or phone rejects TLS | Open `https://localhost:8443` on the laptop and check the certificate SAN and expiry. Verify the installed public CA matches Bootstrap’s file on each device. Keep the debug APK endpoint at `https://localhost:8443`. |
| Installing over an older APK fails | Compare the APKs’ debug signing keys. Use a fresh test device or explicitly remove the previous sandbox app before reinstalling. The Windows database stays on the laptop. |
| Android crashes before sign-in | Record time and reproduction steps. Capture logs with the command below. Compare the same APK on API 35, API 34, and the physical phone. If stock WebView also fails, record the affected emulator or WebView version separately. |

## Android diagnostics and acceptance

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\windows-demo.ps1 -Action CaptureAndroid -Device '<serial>'
```

CaptureAndroid records the SDK, OS, model, ABI, WebView provider and version, APK checksum, and full available ADB logcat buffers. The command stores the capture privately beneath the state directory. For launch testing, use a fresh emulator snapshot with hardware acceleration, wait for Android to finish booting, and record whether cold launch, repeated launch, and sign-in succeed. Compare a minimal stand-alone WebView if the bundled renderer crashes. Share excerpts after redacting device identifiers, tokens, and unrelated app details.

| Target | Proof needed | Status at handoff |
| --- | --- | --- |
| API 35 clean accelerated emulator | Cold and repeat launch, successful sign-in, WebView version and log excerpt | Pending hardware validation |
| API 34 clean accelerated emulator | Cold and repeat launch, successful sign-in, WebView version and log excerpt | Pending hardware validation |
| Windows 11 and physical phone over USB | Successful sign-in, the three scenarios, revocation, pause/resume, and a shared result visible in the browser | Pending laptop and phone connection |
| Previous PR #2 software-only emulator | APK installed and launcher started on API 35. WebView 124 crashed on first launch. Android system processes stopped responding on retry. | Historical, before native sign-in |

On the phone, test the three-minute walkthrough below, then pause and resume a task around approval and stop and restart the laptop backend. Confirm the earlier receipt survives in Tasks. Capture the backend-generated activity for permission denial and any failure or retry. Use a controlled synthetic failure in a test fixture for retry evidence. Device acceptance depends on observed API behavior and receipts after sign-in.

## Three-minute walkthrough

| Time | Action and observed evidence |
| --- | --- |
| 0:00–0:35 | Sign in as Consumer. Grant transaction read, case filing, and travel scopes. Ask to resolve the ₹2,000 failed payment. Show a pending case and review handoff. |
| 0:35–1:20 | Find a Pune–Mumbai bus tomorrow under ₹800. Review the compared fares, explicitly approve, and show the verified sandbox booking reference. |
| 1:20–1:55 | Revoke transaction read, then repeat the payment goal. Show the blocked request and backend policy event. |
| 1:55–2:35 | Sign in as Merchant and grant settlement read and case filing. Reconcile yesterday’s payments. Show the ₹250 discrepancy and pending case receipt. |
| 2:35–3:00 | Reopen the same account’s Tasks on the laptop browser and show the matching receipt and redacted timeline. |

## Automated Windows smoke

From a fresh disposable checkout, use Python 3.12, Node 22, and OpenSSL to run the hosted Windows check locally. This test uses synthetic accounts and a temporary CA that it supplies directly to its HTTPS client.

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\test-windows-demo.ps1 -OpenSsl 'C:\Program Files\Git\usr\bin\openssl.exe'
```

The check exercises the Windows bootstrap, code stability, occupied-port and duplicate-start behavior, certificate rejection, task persistence, shutdown, and backup/reset isolation. It uses the browser-only bundle. The separate phone matrix records native execution.
