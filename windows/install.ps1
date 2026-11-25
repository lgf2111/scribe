# Scribe installer for Windows 10/11 (64-bit). UNTESTED: written on a Mac, please report problems.
#   powershell -ExecutionPolicy Bypass -File windows\install.ps1
# Safe to re-run: upgrades in place and keeps your token. No admin rights needed.
# Whisper runs on the CPU (faster-whisper, small, multilingual). Tailscale Funnel gives it a fixed https address.
$ErrorActionPreference = 'Stop'
$Src    = Split-Path -Parent $PSScriptRoot
$App    = Join-Path $env:LOCALAPPDATA 'Scribe'
$Venv   = Join-Path $App 'venv'
$Py     = Join-Path $Venv 'Scripts\python.exe'
$Config = Join-Path $App 'config.env'
$Log    = Join-Path $App 'server.log'
$Port   = 8765
$Funnel = 8443   # not 443, so an existing Funnel on this PC is left alone
$Task   = 'ScribeServer'

function Step($m) { Write-Host "`n==> $m" -ForegroundColor Cyan }
function Die($m)  { Write-Host "`nERROR: $m" -ForegroundColor Red; exit 1 }

if (-not [Environment]::Is64BitOperatingSystem) { Die 'This needs 64-bit Windows.' }
foreach ($f in 'server\server.py','server\vocab.txt','server\replacements.json','server\requirements-x86_64.txt','tests\fixtures\hello.m4a') {
  if (-not (Test-Path (Join-Path $Src $f))) { Die "Missing file in the Scribe folder: $f (was the whole folder unzipped?)" }
}

Step 'Step 1 of 6: checking Tailscale'
$ts = (Get-Command tailscale -ErrorAction SilentlyContinue).Source
if (-not $ts) { $ts = 'C:\Program Files\Tailscale\tailscale.exe' }
if (-not (Test-Path $ts)) { Die 'Tailscale is not installed. Install it from https://tailscale.com/download, sign in, then run this again.' }
$status = & $ts status --json | ConvertFrom-Json
if ($status.BackendState -ne 'Running') { Die 'Tailscale is not connected. Open it, sign in, then run this again.' }
$hostname = $status.Self.DNSName.TrimEnd('.')
if (-not $hostname) { Die 'Tailscale gave no name for this PC. Turn on MagicDNS at https://login.tailscale.com/admin/dns' }

Write-Host @"

Scribe will set up a private speech-to-text server on THIS PC.
It will DOWNLOAD (needs internet, roughly 1.5 GB):
  - uv (Python tool installer) from https://astral.sh, only if you do not have it
  - Python 3.12 and packages from https://pypi.org (faster-whisper and friends)
  - the small multilingual Whisper model from https://huggingface.co (about 0.5 GB)
It will CREATE: $App (server, settings, your access token), and a Scheduled Task named $Task that starts it at login.
Anyone on the internet can reach the Tailscale Funnel address, so every request must carry your long random token.
"@
if ((Read-Host 'Continue? [y/N]') -notmatch '^[yY]') { Write-Host 'Cancelled. Nothing was changed.'; exit 0 }

Step 'Step 2 of 6: Python environment'
$uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
if (-not $uv) {
  Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
  $uv = Join-Path $env:USERPROFILE '.local\bin\uv.exe'
  if (-not (Test-Path $uv)) { Die 'uv installed but was not found. Open a new PowerShell window and run this again.' }
}
New-Item -ItemType Directory -Force $App | Out-Null
if (-not (Test-Path $Py)) { & $uv venv --python 3.12 $Venv; if ($LASTEXITCODE) { Die 'could not create the Python environment' } }
& $uv pip install --python $Py -r (Join-Path $Src 'server\requirements-x86_64.txt')
if ($LASTEXITCODE) { Die 'package install failed' }

Step 'Step 3 of 6: copying files and creating your settings'
Copy-Item (Join-Path $Src 'server\server.py') $App -Force
foreach ($f in 'vocab.txt','replacements.json') { if (-not (Test-Path (Join-Path $App $f))) { Copy-Item (Join-Path $Src "server\$f") $App } }
New-Item -ItemType Directory -Force (Join-Path $App 'fixtures') | Out-Null
Copy-Item (Join-Path $Src 'tests\fixtures\hello.m4a') (Join-Path $App 'fixtures') -Force
$token = $null
if (Test-Path $Config) { $m = Select-String -Path $Config -Pattern '^SCRIBE_TOKEN=(.+)$'; if ($m) { $token = $m.Matches[0].Groups[1].Value } }
if (-not $token) {
  $b = New-Object byte[] 24; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
  $token = -join ($b | ForEach-Object { $_.ToString('x2') })
  Write-Host 'Made a new access token.'
} else { Write-Host 'Keeping your existing access token.' }
$publicUrl = "https://${hostname}:$Funnel"
@"
# Scribe server settings. Keep this file private.
SCRIBE_PORT=$Port
SCRIBE_TOKEN=$token
SCRIBE_ENGINE=faster
SCRIBE_MODEL=small
SCRIBE_LANGUAGE=auto
SCRIBE_MAX_MB=25
SCRIBE_PUBLIC_URL=$publicUrl
"@ | Set-Content -Encoding ascii $Config
icacls $Config /inheritance:r /grant:r "$($env:USERNAME):(R,W)" | Out-Null   # owner-only

Step 'Step 4 of 6: downloading the Whisper model and testing it (the slow step)'
& $Py (Join-Path $App 'server.py') --selftest (Join-Path $App 'fixtures\hello.m4a')
if ($LASTEXITCODE) { Die 'the test transcription failed. See the messages above.' }

Step 'Step 5 of 6: starting the server now and at every login'
Unregister-ScheduledTask -TaskName $Task -Confirm:$false -ErrorAction SilentlyContinue
$cmd = "& '$Py' -u '$(Join-Path $App 'server.py')' *>> '$Log'"
$action   = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -WindowStyle Hidden -Command `"$cmd`"" -WorkingDirectory $App
$trigger  = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 99 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName $Task -Action $action -Trigger $trigger -Settings $settings | Out-Null
Start-ScheduledTask -TaskName $Task
$ready = $false
foreach ($i in 1..60) {
  try { if ((Invoke-RestMethod "http://127.0.0.1:$Port/health" -Headers @{Authorization="Bearer $token"} -TimeoutSec 5).ready) { $ready = $true; break } } catch {}
  Start-Sleep 2
}
if (-not $ready) { Die "the server did not answer. See the log: $Log" }
Write-Host 'Server is running.'

Step 'Step 6 of 6: giving your PC a fixed address'
Write-Host '(If it prints a link, open it and approve Funnel for your account.)'
& $ts funnel --bg --https=$Funnel $Port

Write-Host @"

Done.
  Address (paste into the shortcut): $publicUrl/transcribe
  Access token:                      $token
  Settings: $Config   Log: $Log

Next: add the Scribe shortcut from the website on your iPhone/iPad and paste the address and token when it asks.
Keep this PC awake while you dictate: Settings > System > Power > Screen and sleep > set "When plugged in, put my device to sleep after" to Never.
Never share the token. Check it any time with windows\Status.ps1.
"@
