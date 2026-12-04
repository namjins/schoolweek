# Create or replace a Canvas token file without echoing the token.
$ErrorActionPreference = 'Stop'
$secretDir = Join-Path $HOME '.config\schoolweek'
$secretFile = Join-Path $secretDir 'canvas_token'
if (Test-Path $secretFile) {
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
    Move-Item -LiteralPath $tmp -Destination $secretFile -Force
    Write-Host 'Canvas token saved.'
} finally {
    $token = $null
    $secure.Dispose()
    if (Test-Path $tmp) { Remove-Item -LiteralPath $tmp -Force }
}
