[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$projectDirectory = Split-Path -Parent $MyInvocation.MyCommand.Path
$taskName = "Spotify Dashboard Remote Agent"
$agentScript = Join-Path $projectDirectory "spotify_remote_agent.py"
$pythonw = Join-Path $projectDirectory ".venv\Scripts\pythonw.exe"
$python = Join-Path $projectDirectory ".venv\Scripts\python.exe"
$currentUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name

if (-not (Test-Path -LiteralPath $agentScript -PathType Leaf)) {
    throw "Remote agent script not found: $agentScript"
}
if (-not (Test-Path -LiteralPath (Join-Path $projectDirectory "firebase-service-account.json") -PathType Leaf)) {
    throw "Local Firebase service-account key is missing from the project folder."
}
if (-not (Test-Path -LiteralPath (Join-Path $projectDirectory "firebase-control.json") -PathType Leaf)) {
    throw "firebase-control.json is missing from the project folder."
}
if (-not (Test-Path -LiteralPath $pythonw -PathType Leaf)) {
    $pythonw = $python
}
if (-not (Test-Path -LiteralPath $pythonw -PathType Leaf)) {
    throw "The existing virtual environment Python was not found."
}

$action = New-ScheduledTaskAction `
    -Execute $pythonw `
    -Argument "`"$agentScript`"" `
    -WorkingDirectory $projectDirectory
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $currentUser
$principal = New-ScheduledTaskPrincipal `
    -UserId $currentUser `
    -LogonType Interactive `
    -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -RestartCount 3 `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -MultipleInstances IgnoreNew

$task = New-ScheduledTask `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Principal $principal `
    -Description "Keeps the authenticated Spotify dashboard controls available while this user is logged in."

Register-ScheduledTask `
    -TaskName $taskName `
    -InputObject $task `
    -Force | Out-Null
Start-ScheduledTask -TaskName $taskName
Write-Host "Installed and started '$taskName' for $currentUser." -ForegroundColor Green
Write-Host "Agent log: $(Join-Path $projectDirectory 'spotify_remote_agent.log')"
