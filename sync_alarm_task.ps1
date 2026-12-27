[CmdletBinding()]
param([switch]$Preview)
$ErrorActionPreference = 'Stop'
$name = 'Daily Devotional Spotify'
$batch = Join-Path $PSScriptRoot 'run_spotify_alarm.bat'
$task = Get-ScheduledTask -TaskPath '\' -TaskName $name
if ($task.Actions.Count -ne 1 -or $task.Actions[0].Execute -ne $batch -or
    $task.Actions[0].Arguments -notin @($null, '', '--scheduled') -or
    $task.Triggers.Count -ne 7 -or !$task.Settings.WakeToRun) {
    throw 'Unexpected alarm task. Check its action, weekly triggers and wake setting before syncing.'
}
$rows = [Console]::In.ReadToEnd() | ConvertFrom-Json
if ($rows.Count -ne 7) { throw 'Seven wake timers are required.' }
$triggers = foreach ($row in $rows) {
    if ($row.day -notin 0..6 -or $row.minute -notin 0..1439 -or $row.enabled -isnot [bool]) {
        throw 'Invalid wake timer.'
    }
    $trigger = New-ScheduledTaskTrigger -Weekly -WeeksInterval 1 -DaysOfWeek ([DayOfWeek]$row.day) -At ([datetime]::Today.AddMinutes($row.minute))
    $trigger.Enabled = $row.enabled
    $trigger
}
function Signature($items) {
    ($items | ForEach-Object {
        '{0}/{1}/{2}/{3}' -f $_.DaysOfWeek, ([datetime]$_.StartBoundary).ToString('HH:mm'), $_.Enabled, $_.WeeksInterval
    } | Sort-Object) -join ', '
}
$expected = Signature $triggers
if ($Preview) { Write-Output "Preview only: $expected"; return }
if ((Signature $task.Triggers) -eq $expected -and $task.Actions[0].Arguments -eq '--scheduled') {
    Write-Output 'Wake timers already match.'
    return
}
$dir = Join-Path $PSScriptRoot '.alarm-state'
New-Item -Path $dir -ItemType Directory -Force | Out-Null
$backup = Join-Path $dir 'original-task.xml'
if (!(Test-Path -LiteralPath $backup)) {
    Export-ScheduledTask -TaskPath '\' -TaskName $name | Set-Content -LiteralPath $backup -Encoding Unicode
}
$action = New-ScheduledTaskAction -Execute $batch -Argument '--scheduled' -WorkingDirectory $PSScriptRoot
Set-ScheduledTask -TaskPath '\' -TaskName $name -Trigger $triggers -Action $action | Out-Null
$updated = Get-ScheduledTask -TaskPath '\' -TaskName $name
if ((Signature $updated.Triggers) -ne $expected -or $updated.Actions[0].Arguments -ne '--scheduled') {
    Set-ScheduledTask -TaskPath '\' -TaskName $name -Trigger $task.Triggers -Action $task.Actions | Out-Null
    throw 'Timer verification failed. Restored the previous triggers and action.'
}
Write-Output "Verified wake timers: $expected"
