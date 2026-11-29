# Local Windows sandbox launcher.
[CmdletBinding()]
param(
    [ValidateSet('Bootstrap', 'Start', 'Status', 'Stop', 'Reset', 'ConnectAndroid', 'CaptureAndroid')]
    [string] $Action = 'Start',
    [switch] $InstallMissing,
    [switch] $BrowserOnly,
    [switch] $TrustLocalCa,
    [switch] $ShowCodes,
    [switch] $InstallApk,
    [string] $Device,
    [string] $TlsCertificate,
    [string] $TlsPrivateKey,
    [string] $TlsCaCertificate
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if ($env:OS -ne 'Windows_NT') { throw 'Run this entry point on Windows 11.' }
if ($Action -ne 'Bootstrap' -and ($InstallMissing -or $BrowserOnly -or $TrustLocalCa -or
        $TlsCertificate -or $TlsPrivateKey -or $TlsCaCertificate)) {
    throw 'Prerequisite installation and TLS provisioning are Bootstrap options.'
}
if ($ShowCodes -and $Action -ne 'Start') { throw 'Use -ShowCodes with Start.' }
if ($InstallApk -and $Action -ne 'ConnectAndroid') { throw 'Use -InstallApk with ConnectAndroid.' }

$WorkspaceRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$Frontend = Join-Path $WorkspaceRoot 'frontend'
$Android = Join-Path $Frontend 'android'
$Controller = Join-Path $PSScriptRoot 'local_demo.py'
$LocalData = [Environment]::GetFolderPath([Environment+SpecialFolder]::LocalApplicationData)
$Hasher = [Security.Cryptography.SHA256]::Create()
try {
    $HashBytes = $Hasher.ComputeHash([Text.Encoding]::UTF8.GetBytes($WorkspaceRoot.ToUpperInvariant()))
} finally {
    $Hasher.Dispose()
}
$Checkout = ([BitConverter]::ToString($HashBytes) -replace '-', '').Substring(0, 24).ToLowerInvariant()
$StateDirectory = Join-Path $LocalData "AwaazLedger\LocalDemo\$Checkout"
$VenvPython = Join-Path $StateDirectory 'venv\Scripts\python.exe'
$RecordedSdk = Join-Path $StateDirectory 'android-sdk.txt'
$Apk = Join-Path $StateDirectory 'artifacts\AwaazLedger-debug.apk'

function Invoke-Checked {
    param([string] $Executable, [string[]] $Arguments = @())
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$([IO.Path]::GetFileName($Executable)) exited with code $LASTEXITCODE."
    }
}

function Command-Path {
    param([string] $Name)
    $Found = Get-Command -Name $Name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($Found) { return $Found.Source }
}

function Use-LocalOcr {
    if (Command-Path 'tesseract.exe') { return }
    $Directory = Join-Path $env:ProgramFiles 'Tesseract-OCR'
    if (Test-Path -LiteralPath (Join-Path $Directory 'tesseract.exe') -PathType Leaf) {
        $env:Path = "$Directory;$env:Path"
    }
}

function Install-Winget {
    param([string] $Id)
    $Winget = Command-Path 'winget.exe'
    if (-not $Winget) { throw 'Install Windows Package Manager or provision the tools manually.' }
    Invoke-Checked $Winget @('install', '--id', $Id, '--exact', '--source', 'winget',
        '--accept-source-agreements', '--accept-package-agreements')
    $env:Path = @(
        [Environment]::GetEnvironmentVariable('Path', 'Machine')
        [Environment]::GetEnvironmentVariable('Path', 'User')
        $env:Path
    ) -join ';'
}

function Find-Python {
    $ErrorActionPreference = 'Continue'
    $Launcher = Command-Path 'py.exe'
    $Python = Command-Path 'python.exe'
    $Check = 'import sys; assert sys.version_info[:2] == (3, 12); print(sys.executable)'
    if ($Launcher) {
        $Path = & $Launcher '-3.12' '-c' $Check 2>$null
        if ($LASTEXITCODE -eq 0) { return $Path }
    }
    if ($Python) {
        $Path = & $Python '-c' $Check 2>$null
        if ($LASTEXITCODE -eq 0) { return $Path }
    }
}

function Find-Npm {
    $Node = Command-Path 'node.exe'
    $Npm = Command-Path 'npm.cmd'
    if ($Node -and $Npm -and (& $Node '--version') -match '^v22\.') { return $Npm }
}

function Find-Jdk {
    $ErrorActionPreference = 'Continue'
    $Candidates = @($env:JAVA_HOME)
    $Javac = Command-Path 'javac.exe'
    if ($Javac) { $Candidates += Split-Path -Parent (Split-Path -Parent $Javac) }
    $Microsoft = Join-Path $env:ProgramFiles 'Microsoft'
    if (Test-Path -LiteralPath $Microsoft -PathType Container) {
        $Candidates += @(Get-ChildItem -LiteralPath $Microsoft -Directory -Filter 'jdk-21*' |
            Sort-Object Name -Descending | Select-Object -ExpandProperty FullName)
    }
    foreach ($Candidate in $Candidates) {
        if (-not $Candidate) { continue }
        $Compiler = Join-Path $Candidate 'bin\javac.exe'
        if ((Test-Path -LiteralPath $Compiler -PathType Leaf) -and
            (& $Compiler '-version' 2>$null) -match '^javac 21(?:\.|$)') { return $Candidate }
    }
}

function Get-AndroidSdk {
    if ($env:ANDROID_HOME) { return $env:ANDROID_HOME }
    if ($env:ANDROID_SDK_ROOT) { return $env:ANDROID_SDK_ROOT }
    if (Test-Path -LiteralPath $RecordedSdk -PathType Leaf) { return (Get-Content -LiteralPath $RecordedSdk -Raw).Trim() }
    return (Join-Path $LocalData 'Android\Sdk')
}

function Get-SdkManager {
    param([string] $Sdk)
    $Tools = Join-Path $Sdk 'cmdline-tools'
    foreach ($Version in @('latest', '12.0')) {
        $Manager = Join-Path $Tools "$Version\bin\sdkmanager.bat"
        if (Test-Path -LiteralPath $Manager -PathType Leaf) { return $Manager }
    }
    if (Test-Path -LiteralPath $Tools -PathType Container) {
        $Manager = Get-ChildItem -LiteralPath $Tools -Recurse -File -Filter 'sdkmanager.bat' | Select-Object -First 1
        if ($Manager) { return $Manager.FullName }
    }
}

function Install-SdkManager {
    param([string] $Sdk)
    $Stage = Join-Path $StateDirectory ("sdk-download-" + [guid]::NewGuid().ToString('N'))
    $null = New-Item -ItemType Directory -Path $Stage
    try {
        $Zip = Join-Path $Stage 'tools.zip'
        $Url = 'https://dl.google.com/android/repository/commandlinetools-win-11076708_latest.zip'
        Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $Zip
        $Expected = '4d6931209eebb1bfb7c7e8b240a6a3cb3ab24479ea294f3539429574b1eec862'
        if ((Get-FileHash -LiteralPath $Zip -Algorithm SHA256).Hash -ne $Expected) {
            throw 'Google SDK command-line tools archive failed its SHA-256 check.'
        }
        Expand-Archive -LiteralPath $Zip -DestinationPath $Stage
        $ToolDirectory = Join-Path $Sdk 'cmdline-tools'
        $null = New-Item -ItemType Directory -Path $ToolDirectory -Force
        $VersionDirectory = Join-Path $ToolDirectory '12.0'
        if (Test-Path -LiteralPath $VersionDirectory) {
            throw "A partial SDK tools installation exists at $VersionDirectory. Repair it before retrying."
        }
        Move-Item -LiteralPath (Join-Path $Stage 'cmdline-tools') -Destination $VersionDirectory
    } finally {
        Remove-Item -LiteralPath $Stage -Recurse -Force
    }
}

function Initialize-Android {
    $Jdk = Find-Jdk
    if (-not $Jdk -and $InstallMissing) {
        Install-Winget 'Microsoft.OpenJDK.21'
        $Jdk = Find-Jdk
    }
    if (-not $Jdk) { throw 'JDK 21 is required. Set JAVA_HOME or use Bootstrap -InstallMissing.' }
    $env:JAVA_HOME = $Jdk
    $Sdk = Get-AndroidSdk
    $env:ANDROID_HOME = $Sdk
    $env:ANDROID_SDK_ROOT = $Sdk
    $Missing = @()
    if (-not (Test-Path -LiteralPath (Join-Path $Sdk 'platform-tools\adb.exe') -PathType Leaf)) { $Missing += 'platform-tools' }
    if (-not (Test-Path -LiteralPath (Join-Path $Sdk 'platforms\android-35\android.jar') -PathType Leaf)) { $Missing += 'platforms;android-35' }
    if (-not (Test-Path -LiteralPath (Join-Path $Sdk 'build-tools\34.0.0\apksigner.bat') -PathType Leaf)) { $Missing += 'build-tools;34.0.0' }
    if ($Missing.Count) {
        if (-not $InstallMissing) { throw "Missing Android SDK packages $($Missing -join ', '). Use Bootstrap -InstallMissing or SDK Manager." }
        $Manager = Get-SdkManager $Sdk
        if (-not $Manager) {
            Install-SdkManager $Sdk
            $Manager = Get-SdkManager $Sdk
        }
        Invoke-Checked $Manager (@("--sdk_root=$Sdk") + $Missing)
    }
    Set-Content -LiteralPath $RecordedSdk -Value $Sdk -Encoding UTF8
}

function Publish-Directory {
    param([string] $Stage, [string] $Target)
    $Previous = "$Target.previous-" + [guid]::NewGuid().ToString('N')
    if (Test-Path -LiteralPath $Target) {
        if ((Get-Item -LiteralPath $Target).Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw "The managed directory $Target must not be a junction or symbolic link."
        }
        Move-Item -LiteralPath $Target -Destination $Previous
    }
    try {
        Move-Item -LiteralPath $Stage -Destination $Target
    } catch {
        if (Test-Path -LiteralPath $Previous) { Move-Item -LiteralPath $Previous -Destination $Target }
        throw
    }
    if (Test-Path -LiteralPath $Previous) { Remove-Item -LiteralPath $Previous -Recurse -Force }
}

function Initialize-Tls {
    $Tls = Join-Path $StateDirectory 'tls'
    $InputCount = @(@($TlsCertificate, $TlsPrivateKey, $TlsCaCertificate) | Where-Object { $_ }).Count
    if ($InputCount -ne 0 -and $InputCount -ne 3) { throw 'Supply the certificate, private key, and CA as a set.' }
    $TlsFiles = @('localhost.pem', 'localhost-key.pem', 'ca.pem')
    $Missing = @($TlsFiles | Where-Object {
        -not (Test-Path -LiteralPath (Join-Path $Tls $_) -PathType Leaf)
    })
    if ($InputCount -eq 3 -or $Missing.Count) {
        $Stage = Join-Path $StateDirectory ('tls-stage-' + [guid]::NewGuid().ToString('N'))
        $null = New-Item -ItemType Directory -Path $Stage
        try {
            if ($InputCount -eq 3) {
                Copy-Item -LiteralPath $TlsCertificate -Destination (Join-Path $Stage $TlsFiles[0])
                Copy-Item -LiteralPath $TlsPrivateKey -Destination (Join-Path $Stage $TlsFiles[1])
                Copy-Item -LiteralPath $TlsCaCertificate -Destination (Join-Path $Stage $TlsFiles[2])
            } else {
                $Mkcert = Command-Path 'mkcert.exe'
                if (-not $Mkcert -and $InstallMissing) {
                    Install-Winget 'FiloSottile.mkcert'
                    $Mkcert = Command-Path 'mkcert.exe'
                }
                if (-not $Mkcert) { throw 'Install mkcert, use -InstallMissing, or supply the local TLS files.' }
                $CaRoot = Join-Path $StateDirectory 'ca-root'
                $null = New-Item -ItemType Directory -Path $CaRoot -Force
                $PreviousCaRoot = $env:CAROOT
                try {
                    $env:CAROOT = $CaRoot
                    Invoke-Checked $Mkcert @('-cert-file', (Join-Path $Stage $TlsFiles[0]),
                        '-key-file', (Join-Path $Stage $TlsFiles[1]), 'localhost')
                } finally {
                    $env:CAROOT = $PreviousCaRoot
                }
                Copy-Item -LiteralPath (Join-Path $CaRoot 'rootCA.pem') -Destination (Join-Path $Stage $TlsFiles[2])
            }
            Publish-Directory $Stage $Tls
        } finally {
            if (Test-Path -LiteralPath $Stage) { Remove-Item -LiteralPath $Stage -Recurse -Force }
        }
    }
    $PublicCa = Join-Path $Tls 'ca.pem'
    if ($TrustLocalCa) { Invoke-Checked 'certutil.exe' @('-user', '-addstore', '-f', 'Root', $PublicCa) }
    Write-Host "Public development CA  $PublicCa"
}

function Invoke-Controller {
    param([string[]] $Arguments)
    if (-not (Test-Path -LiteralPath $VenvPython -PathType Leaf)) { throw 'Run Bootstrap first.' }
    Invoke-Checked $VenvPython (@($Controller, '--state-dir', $StateDirectory) + $Arguments)
}

function Invoke-Bootstrap {
    $Python = Find-Python
    if (-not $Python -and $InstallMissing) {
        Install-Winget 'Python.Python.3.12'
        $Python = Find-Python
    }
    if (-not $Python) { throw 'Python 3.12 is required. Use Bootstrap -InstallMissing or install Python 3.12.' }
    $Npm = Find-Npm
    if (-not $Npm -and $InstallMissing) {
        Install-Winget 'OpenJS.NodeJS.22'
        $Npm = Find-Npm
    }
    if (-not $Npm) { throw 'Node 22 and npm are required on PATH. Use Bootstrap -InstallMissing or install Node 22.' }
    if (-not (Test-Path -LiteralPath $VenvPython -PathType Leaf)) {
        Invoke-Checked $Python @('-m', 'venv', (Join-Path $StateDirectory 'venv'))
    }
    Invoke-Controller @('require-stopped')
    Invoke-Controller @('provision')
    Initialize-Tls
    if (-not $BrowserOnly) { Initialize-Android }

    Invoke-Checked $VenvPython @('-m', 'pip', 'install', '-r', (Join-Path $WorkspaceRoot 'backend\requirements.txt'))
    Invoke-Checked $Npm @('--prefix', $Frontend, 'ci')
    $PreviousApiUrl = $env:VITE_SANDBOX_API_URL
    try {
        $env:VITE_SANDBOX_API_URL = 'https://localhost:8443'
        Invoke-Checked $Npm @('--prefix', $Frontend, 'run', 'build:mobile')
    } finally {
        $env:VITE_SANDBOX_API_URL = $PreviousApiUrl
    }

    if (-not $BrowserOnly) {
        Invoke-Checked $Npm @('--prefix', $Frontend, 'run', 'android:sync')
        Push-Location -LiteralPath $Android
        try {
            Invoke-Checked (Join-Path $Android 'gradlew.bat') @('assembleDebug')
        } finally {
            Pop-Location
        }
        $BuiltApk = Join-Path $Android 'app\build\outputs\apk\debug\app-debug.apk'
        Invoke-Checked (Join-Path $env:ANDROID_HOME 'build-tools\34.0.0\apksigner.bat') @('verify', $BuiltApk)
        $null = New-Item -ItemType Directory -Path (Split-Path -Parent $Apk) -Force
        Copy-Item -LiteralPath $BuiltApk -Destination $Apk -Force
        Write-Host "Debug APK  $Apk"
        Write-Host "SHA-256    $((Get-FileHash -LiteralPath $Apk -Algorithm SHA256).Hash)"
    }

    $Stage = Join-Path $StateDirectory ('web-stage-' + [guid]::NewGuid().ToString('N'))
    try {
        Copy-Item -LiteralPath (Join-Path $Frontend 'dist-mobile') -Destination $Stage -Recurse
        Publish-Directory $Stage (Join-Path $StateDirectory 'web')
    } finally {
        if (Test-Path -LiteralPath $Stage) { Remove-Item -LiteralPath $Stage -Recurse -Force }
    }
    if (-not (Command-Path 'tesseract.exe')) { Write-Host 'Tesseract is optional. Install it for local screenshot OCR.' }
    Write-Host 'Bootstrap complete. Use Start to run from the prepared local files.'
}

function Get-DeviceSerial {
    param([string] $Adb)
    $Lines = @(Invoke-Checked $Adb @('devices', '-l'))
    $Ready = @($Lines | ForEach-Object {
        if ($_ -match '^(\S+)\s+device(?:\s|$)') { $Matches[1] }
    })
    if ($Device -and $Device -cin $Ready) { return $Device }
    if (-not $Device -and $Ready.Count -eq 1) { return $Ready[0] }
    throw 'Select one authorized adb target with -Device. Check USB debugging and the authorization prompt on the phone.'
}

function Invoke-AndroidAction {
    $Adb = Join-Path (Get-AndroidSdk) 'platform-tools\adb.exe'
    if (-not (Test-Path -LiteralPath $Adb -PathType Leaf)) { throw 'ADB is missing. Run full Bootstrap first.' }
    $Serial = Get-DeviceSerial $Adb
    $Target = @('-s', $Serial)
    if ($Action -eq 'ConnectAndroid') {
        if ($InstallApk -and -not (Test-Path -LiteralPath $Apk -PathType Leaf)) {
            throw 'The APK is missing. Run full Bootstrap first.'
        }
        Invoke-Controller @('--require-running', 'status')
        $Mappings = @(Invoke-Checked $Adb ($Target + @('reverse', '--list')))
        if (-not ($Mappings -match '(?:^|\s)tcp:8443\s+tcp:8443\s*$')) {
            Invoke-Checked $Adb ($Target + @('reverse', '--no-rebind', 'tcp:8443', 'tcp:8443'))
        }
        if ($InstallApk) { Invoke-Checked $Adb ($Target + @('install', '-r', $Apk)) }
        Write-Host 'Android port mapped. Trust the public demo CA on this device before signing in.'
        return
    }
    $Capture = Join-Path $StateDirectory ("diagnostics\android-" + (Get-Date -Format 'yyyyMMdd-HHmmss') +
        '-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
    $null = New-Item -ItemType Directory -Path $Capture -Force
    $Details = @(
        "Captured UTC  $([datetime]::UtcNow.ToString('o'))"
        Invoke-Checked $Adb @('version')
        foreach ($Property in @('ro.build.version.release', 'ro.build.version.sdk', 'ro.product.cpu.abi',
                'ro.product.model', 'ro.build.fingerprint', 'ro.kernel.qemu')) {
            $Value = Invoke-Checked $Adb ($Target + @('shell', 'getprop', $Property))
            "$Property  $Value"
        }
        if (Test-Path -LiteralPath $Apk -PathType Leaf) {
            "Staged APK SHA-256  $((Get-FileHash -LiteralPath $Apk -Algorithm SHA256).Hash)"
        }
        Invoke-Checked $Adb ($Target + @('shell', 'dumpsys', 'webviewupdate'))
    )
    $Details | Set-Content -LiteralPath (Join-Path $Capture 'device.txt') -Encoding UTF8
    Invoke-Checked $Adb ($Target + @('logcat', '-b', 'all', '-d', '-v', 'threadtime')) |
        Set-Content -LiteralPath (Join-Path $Capture 'logcat.txt') -Encoding UTF8
    Write-Host "Private diagnostic capture  $Capture"
}

if (-not (Test-Path -LiteralPath $StateDirectory -PathType Container)) {
    if ($Action -eq 'Status') { Write-Output 'Local demo has not been bootstrapped.'; return }
    if ($Action -ne 'Bootstrap') { throw 'Run Bootstrap first.' }
    $null = New-Item -ItemType Directory -Path $StateDirectory -Force
}
if ((Get-Item -LiteralPath $StateDirectory).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw 'The local demo state directory must not be a junction or symbolic link.'
}
if ($Action -eq 'Bootstrap') {
    $CurrentUser = [Security.Principal.WindowsIdentity]::GetCurrent().User
    $System = [Security.Principal.SecurityIdentifier]::new('S-1-5-18')
    $Acl = [Security.AccessControl.DirectorySecurity]::new()
    $Acl.SetOwner($CurrentUser)
    $Acl.SetAccessRuleProtection($true, $false)
    foreach ($Identity in @($CurrentUser, $System)) {
        $Acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
            $Identity, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow'))
    }
    # Persist only the owner and access rules, without requiring audit-policy privileges.
    $Directory = [IO.DirectoryInfo]::new($StateDirectory)
    if ($PSVersionTable.PSEdition -eq 'Desktop') {
        $Directory.SetAccessControl($Acl)
    } else {
        [IO.FileSystemAclExtensions]::SetAccessControl($Directory, $Acl)
    }
}
try {
    $OperationLock = [IO.File]::Open((Join-Path $StateDirectory 'windows-demo.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
} catch {
    throw 'Another local demo action is using this checkout, or the state is not writable.'
}
try {
    switch ($Action) {
        'Bootstrap' { Use-LocalOcr; Invoke-Bootstrap }
        'Start' {
            Use-LocalOcr
            Invoke-Controller @('start')
            if ($ShowCodes) { Invoke-Controller @('codes') }
        }
        'Status' { Invoke-Controller @('status') }
        'Stop' { Invoke-Controller @('stop') }
        'Reset' { Invoke-Controller @('reset') }
        default { Invoke-AndroidAction }
    }
} finally {
    $OperationLock.Dispose()
}
