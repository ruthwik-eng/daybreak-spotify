[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"

$taskName = "Daily Devotional Spotify"
$taskPath = "\"
$projectDirectory = $PSScriptRoot
$batchPath = Join-Path $projectDirectory "run_spotify_alarm.bat"
$currentUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name

$python = Join-Path $projectDirectory '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath (Join-Path $projectDirectory 'playlists.json'))) {
    throw 'Configure playlists.json before installing an alarm.'
}
$defaults = & $python (Join-Path $projectDirectory 'scheduler.py') --defaults
if ($LASTEXITCODE -ne 0) { throw 'Invalid default schedule. Check playlists.json.' }
$days = ($defaults | ConvertFrom-Json).days
$schedule = foreach ($day in [Enum]::GetValues([DayOfWeek])) {
    $clock = [TimeSpan]::Parse($days.($day.ToString()).time)
    [pscustomobject]@{ Day = $day; Hour = $clock.Hours; Minute = $clock.Minutes; Time = $clock.ToString('hh\:mm') }
}

function Write-Step {
    param([Parameter(Mandatory)][string]$Message)

    Write-Host $Message -ForegroundColor Cyan
}

try {
    if (-not (Test-Path -LiteralPath $projectDirectory -PathType Container)) {
        throw "Project folder not found: $projectDirectory"
    }

    if (-not (Test-Path -LiteralPath $batchPath -PathType Leaf)) {
        throw "Batch file not found: $batchPath"
    }

    Write-Step "Creating task..."
    Write-Host "Current Windows user: $currentUser"

    $existingTask = Get-ScheduledTask `
        -TaskName $taskName `
        -TaskPath $taskPath `
        -ErrorAction SilentlyContinue

    if ($null -ne $existingTask) {
        Write-Step "Updating existing weekly triggers without replacing the task..."
        & (Join-Path $projectDirectory '.venv\Scripts\python.exe') (Join-Path $projectDirectory 'scheduler.py') --apply
        if ($LASTEXITCODE -ne 0) { throw 'Schedule update failed.' }
        return
    }
    else {
        Write-Host "No existing task found. Creating a new one."
    }

    $triggers = foreach ($entry in $schedule) {
        Write-Step "Adding $($entry.Day) trigger at $($entry.Time)..."
        $startTime = [datetime]::Today.AddHours($entry.Hour).AddMinutes($entry.Minute).AddMinutes(-2)

        $wakeDay = [DayOfWeek](([int]$entry.Day + ($startTime.Date - [datetime]::Today).Days + 7) % 7)
        New-ScheduledTaskTrigger `
            -Weekly `
            -WeeksInterval 1 `
            -DaysOfWeek $wakeDay `
            -At $startTime
    }

    Write-Step "Configuring task action..."
    $action = New-ScheduledTaskAction `
        -Execute $batchPath `
        -Argument '--scheduled' `
        -WorkingDirectory $projectDirectory

    # Interactive logon means the task runs only while this user is logged in.
    $principal = New-ScheduledTaskPrincipal `
        -UserId $currentUser `
        -LogonType Interactive `
        -RunLevel Limited

    # On-demand execution is allowed by default unless DisallowDemandStart is set.
    $settings = New-ScheduledTaskSettingsSet `
        -WakeToRun `
        -RestartInterval (New-TimeSpan -Minutes 1) `
        -RestartCount 3 `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -MultipleInstances IgnoreNew

    $task = New-ScheduledTask `
        -Action $action `
        -Trigger $triggers `
        -Settings $settings `
        -Principal $principal `
        -Description "Play the devotional Spotify playlist scheduled for the current day."

    Write-Step "Registering task..."
    Register-ScheduledTask `
        -TaskName $taskName `
        -TaskPath $taskPath `
        -InputObject $task `
        -Force | Out-Null

    $createdTask = Get-ScheduledTask `
        -TaskName $taskName `
        -TaskPath $taskPath `
        -ErrorAction Stop

    if ($null -eq $createdTask) {
        throw "Task registration completed, but the task could not be verified."
    }

    Write-Host ""
    Write-Host "Task created successfully." -ForegroundColor Green
    Write-Host "Task name: $taskName"
    Write-Host "Action: $batchPath"
    Write-Host "Start in: $projectDirectory"
    Write-Host "Run as: $currentUser (only when logged on)"
    Write-Host ""
    Write-Host "Final schedule:"

    $schedule |
        Select-Object `
            @{ Name = "Day"; Expression = { $_.Day.ToString() } },
            @{ Name = "Time"; Expression = { $_.Time } } |
        Format-Table -AutoSize |
        Out-Host

    Write-Host "Windows starts preparation two minutes before the playback times above."
}
catch {
    Write-Host "Task Scheduler setup failed: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host ""
    Write-Host "If this is a permission error, open PowerShell as Administrator and run the setup command again." -ForegroundColor Yellow
    exit 1
}
