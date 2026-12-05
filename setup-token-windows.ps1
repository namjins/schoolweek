# Create or replace a Canvas token file without echoing the token.
param([string]$SecretPath)
$ErrorActionPreference = 'Stop'
$configured = -not $SecretPath
if ($configured) {
    if ($env:SCHOOLWEEK_SECRET_PATH) { throw 'Remove the SCHOOLWEEK_SECRET_PATH environment variable so Docker Compose uses this installation’s configuration.' }
    Push-Location $PSScriptRoot
    try {
        $entry = & docker compose config --environment | Where-Object { $_.StartsWith('SCHOOLWEEK_SECRET_PATH=') }
        if ($LASTEXITCODE -ne 0 -or -not $entry) { throw 'Could not find this installation’s token file. Check .env and see README.md.' }
        $SecretPath = $entry.Substring('SCHOOLWEEK_SECRET_PATH='.Length)
    } finally { Pop-Location }
}
if (-not [IO.Path]::IsPathRooted($SecretPath)) { $SecretPath = Join-Path $PSScriptRoot $SecretPath }
$secretFile = [IO.Path]::GetFullPath($SecretPath)
if ($secretFile -eq (Join-Path $HOME '.config\schoolweek\canvas_token')) { throw 'This is the old shared token path. Move this installation to its own token file first. See README.md.' }
$secretDir = Split-Path -Parent $secretFile
$entry = $secretFile
while ($entry) {
    $item = Get-Item -LiteralPath $entry -Force -ErrorAction SilentlyContinue
    if ($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Choose a token path without filesystem links.' }
    $entry = Split-Path -Parent $entry
}
if (Test-Path $secretFile) {
    if (-not (Test-Path -LiteralPath $secretFile -PathType Leaf)) { throw 'Choose a private, regular token file.' }
    if (-not $configured) { throw 'Use the installation’s Docker Compose configuration to replace an existing token.' }
    Write-Host 'Changing the Canvas token makes the encrypted cache and hidden settings unreadable until the original token is restored.'
    if ((Read-Host 'Type REPLACE to continue') -cne 'REPLACE') { throw 'Token replacement cancelled.' }
}
New-Item -ItemType Directory -Path $secretDir -Force | Out-Null
$secure = Read-Host 'Paste your Canvas access token (input is hidden)' -AsSecureString
$ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
try { $token = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
$tmp = Join-Path $secretDir ('.canvas_token-' + [Guid]::NewGuid().ToString('N'))
try {
    if ([string]::IsNullOrWhiteSpace($token) -or $token.Contains("`n") -or $token.Contains("`r")) { throw 'The token cannot be empty or contain a newline.' }
    $acl = New-Object System.Security.AccessControl.FileSecurity
    $acl.SetAccessRuleProtection($true, $false)
    $sid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User
    $rule = New-Object System.Security.AccessControl.FileSystemAccessRule($sid, 'FullControl', 'Allow')
    $acl.AddAccessRule($rule)
    $file = New-Object System.IO.FileStream($tmp, [System.IO.FileMode]::CreateNew, [System.Security.AccessControl.FileSystemRights]::Write, [System.IO.FileShare]::None, 4096, [System.IO.FileOptions]::None, $acl)
    try { $bytes = [Text.Encoding]::UTF8.GetBytes($token); $file.Write($bytes, 0, $bytes.Length); $file.Flush() } finally { $file.Dispose(); if ($bytes) { [Array]::Clear($bytes, 0, $bytes.Length) } }
    if ($configured) {
        Get-Content -LiteralPath $tmp -Raw | & docker compose --project-directory $PSScriptRoot run --rm --no-deps -T dashboard python /app/server.py --check-docker-token
        if ($LASTEXITCODE -ne 0) { throw 'The replacement token was rejected. Your existing token is still in place.' }
    }
    Move-Item -LiteralPath $tmp -Destination $secretFile -Force
    Write-Host 'Canvas token saved.'
} finally {
    $token = $null
    $secure.Dispose()
    if (Test-Path $tmp) { Remove-Item -LiteralPath $tmp -Force }
}
