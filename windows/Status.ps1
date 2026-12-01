# Shows whether Scribe is online on this PC: the local server and the public address.
$cfg = Join-Path $env:LOCALAPPDATA 'Scribe\config.env'
if (-not (Test-Path $cfg)) { Write-Host 'Scribe is not installed.'; exit 1 }
$c = @{}; Get-Content $cfg | Where-Object { $_ -match '^[A-Z_]+=' } | ForEach-Object { $k,$v = $_ -split '=',2; $c[$k] = $v }
function Check($url) { try { [bool](Invoke-RestMethod "$url/health" -Headers @{Authorization="Bearer $($c.SCRIBE_TOKEN)"} -TimeoutSec 8).ready } catch { $false } }
if (Check "http://127.0.0.1:$($c.SCRIBE_PORT)") { 'Server on this PC:  ONLINE' } else { "Server on this PC:  OFFLINE (see $env:LOCALAPPDATA\Scribe\server.log)" }
"`nTo add the shortcut on another device, paste these when it asks:`n  Server address: $($c.SCRIBE_PUBLIC_URL)/transcribe"
Set-Clipboard $c.SCRIBE_TOKEN; '  Access token:   copied to your clipboard (paste it into the token box)'
if (Check $c.SCRIBE_PUBLIC_URL) { "Public address:     ONLINE  $($c.SCRIBE_PUBLIC_URL)" } else { "Public address:     OFFLINE  $($c.SCRIBE_PUBLIC_URL) (is Tailscale connected?)" }
