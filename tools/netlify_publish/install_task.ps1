<#
Registers the publication watcher in Task Scheduler for the current user (runs only while
the user is logged on, so its windows are visible) and puts a desktop shortcut for a manual
check. -Remove deletes both.

The check times are not set here: they live in config.ini. The task starts the watcher every
5 minutes and the watcher decides itself whether a check is due.
#>
param([switch]$Remove)
$ErrorActionPreference = 'Stop'

$taskName = 'SchedGen Stundenplan Netlify'
$shortcutPath = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Stundenplan Website.lnk'

if ($Remove) {
    if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    }
    if (Test-Path $shortcutPath) { Remove-Item $shortcutPath }
    Write-Output "Removed: task '$taskName' and shortcut '$shortcutPath'."
    return
}

$pythonw = (Get-Command pythonw.exe).Source
$script = Join-Path $PSScriptRoot 'watcher.py'
if (-not (Test-Path (Join-Path $PSScriptRoot 'config.ini'))) {
    throw "config.ini is missing: copy config.example.ini to config.ini and fill it in."
}

$action = New-ScheduledTaskAction -Execute $pythonw -Argument ('"{0}"' -f $script) -WorkingDirectory $PSScriptRoot
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 5)
$taskSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 4)
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $taskSettings `
    -Principal $principal -Force `
    -Description 'Compares Stundenplan_Gruppen.html in OneDrive with stundenplan.kolibri-dresden.de at the times of config.ini and offers to publish it to Netlify.' |
    Out-Null

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $pythonw
$shortcut.Arguments = ('"{0}" --manual' -f $script)
$shortcut.WorkingDirectory = $PSScriptRoot
$shortcut.Description = 'Stundenplan: OneDrive mit der Website vergleichen und veroeffentlichen'
$shortcut.Save()

Write-Output "Installed: task '$taskName' (every 5 minutes) and shortcut '$shortcutPath'."
