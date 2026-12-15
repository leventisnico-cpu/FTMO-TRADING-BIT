# Started by the Windows task "SPY routine wake" (Nico approved 2026-12-15), which wakes the
# PC at 09:25 and 16:25 on weekdays (this PC's clock is New York time). The task keeps the PC
# out of standby while this script runs, so it only waits: until 11:05 in the morning, 17:15
# in the afternoon. It changes no setting. Log: tradingview\wake_log.csv
param([string]$Until = "")
$now = Get-Date
if ($Until) { $end = [datetime]::Parse($Until) }
elseif ($now.Hour -lt 12) { $end = $now.Date.AddHours(11).AddMinutes(5) }
else { $end = $now.Date.AddHours(17).AddMinutes(15) }
$log = Join-Path $PSScriptRoot "..\tradingview\wake_log.csv"
if (-not (Test-Path $log)) { "started,until" | Out-File $log -Encoding utf8 }
"$($now.ToString('yyyy-MM-dd HH:mm:ss')),$($end.ToString('HH:mm'))" | Out-File $log -Append -Encoding utf8
while ((Get-Date) -lt $end) { Start-Sleep -Seconds 30 }
