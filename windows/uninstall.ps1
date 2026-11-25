# Removes Scribe from this PC: the scheduled task, the Funnel on port 8443, and %LOCALAPPDATA%\Scribe.
$ts = (Get-Command tailscale -ErrorAction SilentlyContinue).Source; if (-not $ts) { $ts = 'C:\Program Files\Tailscale\tailscale.exe' }
Unregister-ScheduledTask -TaskName ScribeServer -Confirm:$false -ErrorAction SilentlyContinue
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*Scribe\server.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
if (Test-Path $ts) { & $ts funnel --https=8443 off }
Remove-Item -Recurse -Force (Join-Path $env:LOCALAPPDATA 'Scribe') -ErrorAction SilentlyContinue
Write-Host 'Scribe removed. Delete the shortcut in the Shortcuts app too.'
