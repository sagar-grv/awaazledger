# Run only in a disposable checkout with Python 3.12 and Node 22.
[CmdletBinding()]
param([Parameter(Mandatory)] [string] $OpenSsl)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$Demo = Join-Path $PSScriptRoot 'windows-demo.ps1'
$Initial = @(& $Demo -Action Status)
if (-not ($Initial -contains 'Local demo has not been bootstrapped.')) {
    throw 'Run the smoke check in a fresh disposable checkout.'
}
$Temporary = Join-Path ([IO.Path]::GetTempPath()) ('awaaz-smoke-' + [guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $Temporary
$Certificate = Join-Path $Temporary 'localhost.pem'
$Key = Join-Path $Temporary 'localhost-key.pem'
$State = $null

function Expect-Refusal {
    param([scriptblock] $Command)
    $Failed = $false
    try { & $Command } catch { $Failed = $true }
    if (-not $Failed) { throw 'Expected the unsafe operation to be refused.' }
}

function Invoke-HttpsProbe {
    param([string] $Stage, [string] $Python)
    @'
from http.client import HTTPSConnection
import json
from pathlib import Path
import ssl
import sys
from uuid import uuid4

state, stage = Path(sys.argv[1]), sys.argv[2]
api = "/api/v1/sandbox"
context = ssl.create_default_context(cafile=state / "tls" / "ca.pem")

def request(path, method="GET", body=None, token=None, tls=context):
    headers = {"Content-Type": "application/json"} if body is not None else {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    connection = HTTPSConnection("localhost", 8443, timeout=5, context=tls)
    try:
        connection.request(method, path, json.dumps(body) if body is not None else None, headers)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()

if stage == "record":
    try:
        request(api + "/health", tls=ssl.create_default_context())
    except ssl.SSLCertVerificationError:
        pass
    else:
        raise AssertionError("A client without the demo CA must reject the HTTPS certificate.")
status, health = request(api + "/health")
assert status == 200 and json.loads(health) == {"status": "ok", "mode": "sandbox", "simulated": True}
status, html = request("/")
assert status == 200 and b"AwaazLedger" in html
assert request("/codes.json")[0] == 404
assert request(api + "/tasks")[0] == 401
code = json.loads((state / "codes.json").read_text(encoding="utf-8"))["consumer"]
status, session = request(api + "/session", "POST", {"account": "consumer", "code": code})
assert status == 200
token = json.loads(session)["token"]
marker = state / "smoke-task.txt"
if stage == "record":
    status, task = request(api + "/tasks", "POST", {
        "text": "Open a sandbox support case", "request_key": uuid4().hex,
    }, token)
    assert status == 201
    marker.write_text(json.loads(task)["id"], encoding="utf-8")
else:
    status, task = request(api + "/tasks/" + marker.read_text(encoding="utf-8"), token=token)
    assert status == 200 and json.loads(task)["agent"] == "support"
print(f"Bundled web, TLS, sandbox authentication, and task {stage} passed.")
'@ | & $Python '-' $State $Stage
    if ($LASTEXITCODE -ne 0) { throw "The local HTTPS smoke check failed during $Stage." }
}

$Tls = @{ TlsCertificate = $Certificate; TlsPrivateKey = $Key; TlsCaCertificate = $Certificate }
try {
    $Arguments = @('req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1', '-subj', '/CN=localhost',
        '-addext', 'subjectAltName=DNS:localhost', '-keyout', $Key, '-out', $Certificate)
    & $OpenSsl @Arguments
    if ($LASTEXITCODE -ne 0) { throw 'Could not generate the one-day smoke-test certificate.' }
    $Output = @(& $Demo -Action Bootstrap -BrowserOnly @Tls)
    $Output | ForEach-Object { Write-Host $_ }
    $StateLine = @($Output | Where-Object { "$_" -like 'Demo state ready at *' })
    if ($StateLine.Count -ne 1) { throw 'Could not locate the smoke-test state directory.' }
    $State = $StateLine[0].Substring('Demo state ready at '.Length)
    $Python = Join-Path $State 'venv\Scripts\python.exe'
    $StateAcl = Get-Acl -LiteralPath $State
    $SidType = [Security.Principal.SecurityIdentifier]
    $CurrentSid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $Rules = @($StateAcl.GetAccessRules($true, $true, $SidType))
    $AllowedSids = @($CurrentSid, 'S-1-5-18')
    if (-not $StateAcl.AreAccessRulesProtected -or $StateAcl.GetOwner($SidType).Value -ne $CurrentSid -or
        $Rules.Count -ne 2 -or @(Compare-Object $AllowedSids $Rules.IdentityReference.Value).Count -ne 0 -or
        @($Rules | Where-Object { $_.FileSystemRights -ne 'FullControl' -or $_.AccessControlType -ne 'Allow' -or
                $_.InheritanceFlags -ne 'ContainerInherit, ObjectInherit' -or $_.PropagationFlags -ne 'None' }).Count) {
        throw 'The demo state must be owned by the current user and restrict access to that user and SYSTEM.'
    }
    $Codes = Join-Path $State 'codes.json'
    $InitialCodes = (Get-FileHash -LiteralPath $Codes -Algorithm SHA256).Hash
    & $Demo -Action Bootstrap -BrowserOnly @Tls
    if ((Get-FileHash -LiteralPath $Codes -Algorithm SHA256).Hash -ne $InitialCodes) {
        throw 'Repeating Bootstrap changed the provisioned codes.'
    }

    $Port = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 8443)
    $Port.ExclusiveAddressUse = $true
    $Port.Start()
    try { Expect-Refusal { & $Demo -Action Start } } finally { $Port.Stop() }
    & $Demo -Action Start
    $Run = Join-Path $State 'run.json'
    $First = Get-Content -LiteralPath $Run -Raw
    & $Demo -Action Start
    if ((Get-Content -LiteralPath $Run -Raw) -ne $First) { throw 'Duplicate Start replaced the managed process.' }
    $Status = @(& $Demo -Action Status) -join [Environment]::NewLine
    foreach ($Property in (Get-Content -LiteralPath $Codes -Raw | ConvertFrom-Json).PSObject.Properties) {
        if ($Status.Contains($Property.Value)) { throw 'Status exposed a local code.' }
    }
    Expect-Refusal { & $Demo -Action Reset }
    Invoke-HttpsProbe 'record' $Python
    & $Demo -Action Stop
    & $Demo -Action Stop
    & $Demo -Action Start
    Invoke-HttpsProbe 'persist' $Python
    & $Demo -Action Stop

    $Legacy = Join-Path $State 'awaazledger.db'
    Set-Content -LiteralPath $Legacy -Value 'legacy sentinel' -Encoding UTF8
    $LegacyHash = (Get-FileHash -LiteralPath $Legacy -Algorithm SHA256).Hash
    & $Demo -Action Reset
    $Backups = @(Get-ChildItem -LiteralPath (Join-Path $State 'backups') -Filter '*.sqlite3')
    if ((Test-Path -LiteralPath (Join-Path $State 'sandbox.sqlite3')) -or $Backups.Count -ne 1 -or
        (Get-FileHash -LiteralPath $Legacy -Algorithm SHA256).Hash -ne $LegacyHash) {
        throw 'Reset must back up only the managed sandbox database.'
    }
    if ((Get-FileHash -LiteralPath $Codes -Algorithm SHA256).Hash -ne $InitialCodes) {
        throw 'Reset changed the provisioned codes.'
    }
    Write-Host 'Windows bootstrap, port collision, prepared-bundle start, duplicate start, persistence, shutdown, and reset passed.'
} finally {
    if ($State) { & $Demo -Action Stop }
    Remove-Item -LiteralPath $Temporary -Recurse -Force
}
