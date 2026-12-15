# Keeps the PC (and screen) awake through the SPY paper routine's windows.
# Started by the Windows task "SPY routine wake" (wakes the PC at 09:25 and 16:25 weekdays,
# New York time = this PC's clock). Morning: awake until 11:05. Afternoon: until 17:15.
# Nico approved this on 2026-12-15. It changes no setting; it only holds a power request
# while it runs, then Windows sleeps as usual. Log: tradingview\wake_log.csv
param([string]$Until = "")
$ErrorActionPreference = "Stop"
Add-Type -Namespace Win32 -Name Power -MemberDefinition @"
[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint esFlags);
"@
$now = Get-Date
if ($Until) { $end = [datetime]::Parse($Until) }
elseif ($now.Hour -lt 12) { $end = $now.Date.AddHours(11).AddMinutes(5) }
else { $end = $now.Date.AddHours(17).AddMinutes(15) }
$log = Join-Path $PSScriptRoot "..\tradingview\wake_log.csv"
if (-not (Test-Path $log)) { "started,until" | Out-File $log -Encoding utf8 }
"$($now.ToString('yyyy-MM-dd HH:mm:ss')),$($end.ToString('HH:mm'))" | Out-File $log -Append -Encoding utf8
# ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
[void][Win32.Power]::SetThreadExecutionState([uint32]"0x80000003")
while ((Get-Date) -lt $end) { Start-Sleep -Seconds 30 }
[void][Win32.Power]::SetThreadExecutionState([uint32]"0x80000000")
