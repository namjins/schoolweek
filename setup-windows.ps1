# Guided first-time setup for Windows PowerShell. Existing settings are preserved.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (Test-Path '.env') { throw 'An .env file already exists. Setup will not replace it; see README.md.' }
foreach ($name in @('SCHOOLWEEK_CANVAS_URL','SCHOOLWEEK_LAN_IP','SCHOOLWEEK_TIMEZONE','SCHOOLWEEK_PORT','SCHOOLWEEK_SECRET_PATH')) {
    if ([Environment]::GetEnvironmentVariable($name)) { throw "Remove the $name environment variable before guided setup; it would override your answers." }
}
& docker compose version | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Docker Compose is not available. Install and start Docker Desktop.' }
& docker info 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Docker is not ready. Start Docker Desktop and try again.' }
Write-Host 'Schoolweek setup: have your Canvas address, local IP address, time zone, and Canvas access token ready.'
$canvasUrl = Read-Host 'Canvas address (example: https://school.instructure.com)'
$parsed = $null
if (-not [Uri]::TryCreate($canvasUrl, [UriKind]::Absolute, [ref]$parsed) -or $parsed.Scheme -ne 'https' -or $parsed.UserInfo -or $parsed.AbsolutePath -ne '/' -or $parsed.Query -or $parsed.Fragment) { throw 'Enter the Canvas HTTPS address only, without a path.' }
$canvasUrl = $parsed.GetLeftPart([UriPartial]::Authority)
$ipText = Read-Host 'This computer local IPv4 address (example: 192.168.1.10)'
$ip = $null
if (-not [System.Net.IPAddress]::TryParse($ipText, [ref]$ip) -or $ip.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork) { throw 'Enter a private local IPv4 address.' }
$octets = $ip.GetAddressBytes()
if (-not ($octets[0] -eq 10 -or ($octets[0] -eq 172 -and $octets[1] -ge 16 -and $octets[1] -le 31) -or ($octets[0] -eq 192 -and $octets[1] -eq 168))) { throw 'Enter a private local IPv4 address (10.x, 172.16–31.x, or 192.168.x).' }
$zone = Read-Host 'IANA time zone (example: America/Denver or America/New_York)'
if ($zone -notmatch '^[A-Za-z0-9_+/-]+$' -or $zone.StartsWith('/') -or $zone.Contains('..')) { throw 'Enter a time zone such as America/Denver.' }
$secretDir = Join-Path $HOME '.config\schoolweek'
$secretFile = Join-Path $secretDir 'canvas_token'
$pathForCompose = $secretFile.Replace('\', '/')
if ($pathForCompose.Contains("'") -or $pathForCompose.Contains("`n") -or $pathForCompose.Contains("`r")) { throw 'Your home folder path contains an unsupported character. See README.md.' }
if (Test-Path $secretFile) {
    if ((Read-Host "A token file already exists. Does it belong to ${canvasUrl}? Type YES to reuse it") -cne 'YES') { throw 'Setup cancelled; the token was not changed.' }
} else {
    & (Join-Path $PSScriptRoot 'setup-token-windows.ps1')
}

$config = "SCHOOLWEEK_CANVAS_URL=$canvasUrl`nSCHOOLWEEK_LAN_IP=$ipText`nSCHOOLWEEK_TIMEZONE=$zone`nSCHOOLWEEK_SECRET_PATH='$pathForCompose'`n"
[System.IO.File]::WriteAllText((Join-Path $PSScriptRoot '.env'), $config, (New-Object System.Text.UTF8Encoding($false)))
Write-Host 'Building and starting the dashboard. This may take a few minutes.'
& docker compose up --build -d
if ($LASTEXITCODE -ne 0) { throw 'Docker could not start the dashboard. See README.md for troubleshooting.' }
Write-Host 'Choose a four-character dashboard PIN for hiding assignments.'
& docker compose exec dashboard python /app/server.py --set-parent-password
if ($LASTEXITCODE -ne 0) { throw 'The dashboard started, but the PIN was not saved. See README.md to set it later.' }
Write-Host 'Dashboard: http://127.0.0.1:8765'
Write-Host "Other devices on your trusted network: http://${ipText}:8765"
