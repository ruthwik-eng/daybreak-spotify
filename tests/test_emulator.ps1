param(
    [string]$Python = '.\.venv\Scripts\python.exe',
    [string]$Modules = '.\.alarm-state\qa\node_modules'
)
$ErrorActionPreference = 'Stop'
Push-Location (Split-Path -Parent $PSScriptRoot)
$originalNode = $env:NODE_PATH
$originalHost = $env:FIRESTORE_EMULATOR_HOST
$server = $null
try {
    New-Item -Path '.alarm-state' -ItemType Directory -Force | Out-Null
    $env:NODE_PATH = (Resolve-Path -LiteralPath $Modules).Path
    $env:FIRESTORE_EMULATOR_HOST = '127.0.0.1:18791'
    $jar = Get-ChildItem "$env:USERPROFILE\.cache\firebase\emulators\cloud-firestore-emulator-*.jar" |
         Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (!$jar) { throw 'Run firebase setup:emulators:firestore first.' }
    $server = Start-Process java -ArgumentList @('-jar',('"' + $jar.FullName + '"'),'--host','127.0.0.1',
        '--port','18791','--project_id','demo-spotify','--rules','firestore.rules') -WindowStyle Hidden -PassThru
    for ($i=0; $i -lt 40; $i++) {
        if ($server.HasExited) { throw 'Emulator failed to start.' }
        try {
            $conn = New-Object Net.Sockets.TcpClient('127.0.0.1',18791)
            $conn.Close()
            break
        } catch { Start-Sleep -Milliseconds 500 }
    }
    node tests\rules.cjs
    if ($LASTEXITCODE -ne 0) { throw 'Rules tests failed.' }
    & $Python -B -m tests.emulator_agent
    if ($LASTEXITCODE -ne 0) { throw 'Agent integration tests failed.' }
    firebase emulators:exec --config tests/firebase.test.json --non-interactive --project demo-spotify --only auth "node tests/dashboard_smoke.cjs"
    if ($LASTEXITCODE -ne 0) { throw 'Browser tests failed.' }
} finally {
    if ($server -and !$server.HasExited) { Stop-Process -InputObject $server }
    $env:NODE_PATH = $originalNode
    $env:FIRESTORE_EMULATOR_HOST = $originalHost
    Pop-Location
}
