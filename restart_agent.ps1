[CmdletBinding()]
param([switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
$name = 'Spotify Dashboard Remote Agent'
$agent = Join-Path $PSScriptRoot 'spotify_remote_agent.py'
$exe = Join-Path $PSScriptRoot '.venv\Scripts\pythonw.exe'
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$task = Get-ScheduledTask -TaskName $name -TaskPath '\'
if ($task.Actions.Count -ne 1 -or $task.Actions[0].Execute -ne $exe -or
    $task.Actions[0].Arguments -ne ('"' + $agent + '"') -or $task.State -eq 'Disabled') {
    throw 'Unexpected remote agent task. Check its path, arguments and enabled state.'
}
function AgentProcesses {
    Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" |
        Where-Object { $_.CommandLine -and $_.CommandLine.Contains($agent) }
}
Push-Location $PSScriptRoot
try {
    & $python -B -c "import spotify_remote_agent as a; print('Agent dependencies OK')"
    if ($LASTEXITCODE -ne 0) { throw 'Check the project Python installation.' }
    if ($CheckOnly) {
        Write-Output "Verified task: $name ($($task.State))"
        return
    }
    if ($task.State -eq 'Running') {
        Stop-ScheduledTask -TaskName $name -TaskPath '\'
    }
    for ($i = 0; $i -lt 15; $i++) {
        if (!(AgentProcesses) -and (Get-ScheduledTask -TaskName $name -TaskPath '\').State -eq 'Ready') { break }
        Start-Sleep -Seconds 1
    }
    if ($i -eq 15) { throw 'The old agent has not stopped. Not starting a duplicate.' }
    Start-ScheduledTask -TaskName $name -TaskPath '\'
    Start-Sleep -Seconds 4
    if ((Get-ScheduledTask -TaskName $name -TaskPath '\').State -ne 'Running' -or !(AgentProcesses)) {
        throw 'Agent did not stay running. Check spotify_remote_agent.log.'
    }
    Write-Output 'Remote agent restarted. Check spotify_remote_agent.log for connection status.'
} finally {
    Pop-Location
}
