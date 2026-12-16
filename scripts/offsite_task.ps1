<#
Registers the nightly off-server backup of Docautomate on this PC (Windows Task Scheduler).

    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\offsite_task.ps1            # register / update
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\offsite_task.ps1 -Remove    # take it away

The task runs scripts\offsite_pull.py (copied next to the backup, so a branch switch in the code folder cannot
break it) every night at 03:30 with pythonw (no window). If the PC was off at 03:30 it runs as soon as it is
on again (StartWhenAvailable). It runs only while this user is signed in, under this user's own SSH key.
The copy is in -Dest; what happened is in -Dest\offsite.log and -Dest\LAST_OK.json.
#>
param(
    [string]$Dest = (Join-Path $env:USERPROFILE 'docautomate-backups'),
    [string]$Python = 'C:\lab\docautomate\app\.venv\Scripts\pythonw.exe',
    [string]$At = '03:30',
    [switch]$Remove
)
$ErrorActionPreference = 'Stop'
$name = 'Docautomate off-server backup'

if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
    Write-Output "removed task '$name' (the copy in $Dest is kept)"
    return
}
if (-not (Test-Path $Python)) { throw "pythonw not found: $Python" }
New-Item -ItemType Directory -Force -Path $Dest | Out-Null
$script = Join-Path $Dest 'offsite_pull.py'
Copy-Item -Force (Join-Path $PSScriptRoot 'offsite_pull.py') $script

$action = New-ScheduledTaskAction -Execute $Python -Argument "`"$script`" --dest `"$Dest`"" -WorkingDirectory $Dest
$trigger = New-ScheduledTaskTrigger -Daily -At $At
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Hours 6) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings -Principal $principal `
    -Description 'Pulls a checked copy of the Docautomate databases and files from the server (scripts/offsite_pull.py).' `
    -Force | Out-Null
$t = Get-ScheduledTask -TaskName $name
Write-Output "task '$name': $($t.State), daily at $At, copy in $Dest, script $script"
