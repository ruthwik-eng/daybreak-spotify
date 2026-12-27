[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$ProjectId,
    [switch]$StageOnly
)

$ErrorActionPreference = "Stop"
$projectDirectory = Split-Path -Parent $MyInvocation.MyCommand.Path
$publicDirectory = Join-Path $projectDirectory "dashboard_build"
$webConfigPath = Join-Path $projectDirectory "firebase-config.json"
$requiredFiles = @(
    (Join-Path $projectDirectory "dashboard\index.html"),
    (Join-Path $projectDirectory "dashboard\app.js"),
    $webConfigPath,
    (Join-Path $projectDirectory "firebase-control.json"),
    (Join-Path $projectDirectory "firestore.owner.rules")
)

foreach ($file in $requiredFiles) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
        throw "Required Firebase setup file is missing: $file"
    }
}

$webConfig = Get-Content -LiteralPath $webConfigPath -Raw | ConvertFrom-Json
$controlConfigPath = Join-Path $projectDirectory "firebase-control.json"
$controlConfig = Get-Content -LiteralPath $controlConfigPath -Raw | ConvertFrom-Json
if ($webConfig.projectId -ne $ProjectId) {
    throw "firebase-config.json projectId must match -ProjectId ('$ProjectId')."
}
if ($controlConfig.project_id -ne $ProjectId) {
    throw "firebase-control.json project_id must match -ProjectId ('$ProjectId')."
}
foreach ($property in @("apiKey", "authDomain", "projectId", "appId")) {
    if ([string]::IsNullOrWhiteSpace([string]$webConfig.$property)) {
        throw "firebase-config.json is missing '$property'."
    }
    if ([string]$webConfig.$property -match "^(paste-|your-)") {
        throw "Replace the placeholder for '$property' in firebase-config.json."
    }
}
$serviceAccountPath = [string]$controlConfig.service_account_file
if ([string]::IsNullOrWhiteSpace($serviceAccountPath)) {
    throw "firebase-control.json must name the local service account file."
}
if (-not [System.IO.Path]::IsPathRooted($serviceAccountPath)) {
    $serviceAccountPath = Join-Path $projectDirectory $serviceAccountPath
}
if (-not (Test-Path -LiteralPath $serviceAccountPath -PathType Leaf)) {
    throw "The local Firebase service-account file is missing. It will not be uploaded."
}
$firestoreRules = Get-Content -LiteralPath (Join-Path $projectDirectory "firestore.owner.rules") -Raw
if ($firestoreRules.Contains("REPLACE_WITH_YOUR_GOOGLE_EMAIL")) {
    throw "Replace the owner email placeholder in firestore.owner.rules before deployment."
}

New-Item -ItemType Directory -Path $publicDirectory -Force | Out-Null
$assets = @("index.html", "app.js", "ui.js", "sw.js", "manifest.webmanifest", "offline.html", "style.css", "sunrise.svg")
$allowedPublicFiles = $assets + @("firebase-config.json", "icon-192.png", "icon-512.png")
$unexpectedFiles = Get-ChildItem -LiteralPath $publicDirectory -Force |
    Where-Object { $_.PSIsContainer -or $_.Name -notin $allowedPublicFiles -or ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) }
if ($unexpectedFiles) {
    $names = ($unexpectedFiles | Select-Object -ExpandProperty Name) -join ", "
    throw "Review unexpected files in dashboard_build before deploying: $names"
}

foreach ($asset in $assets) {
    Copy-Item -LiteralPath (Join-Path $projectDirectory "dashboard\$asset") -Destination $publicDirectory -Force
}
$publicKeys = @('apiKey','authDomain','projectId','appId','messagingSenderId','storageBucket','measurementId','vapidKey')
$publicConfig = @{}
foreach ($key in $publicKeys) {
    if ($webConfig.$key -is [string]) { $publicConfig[$key] = $webConfig.$key }
}
$publicConfig | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $publicDirectory 'firebase-config.json') -Encoding UTF8
Add-Type -AssemblyName System.Drawing
foreach ($size in @(192,512)) {
    $bitmap = New-Object System.Drawing.Bitmap($size,$size)
    $g = [Drawing.Graphics]::FromImage($bitmap)
    $g.SmoothingMode = 'AntiAlias'
    $scale = $size / 100
    $g.ScaleTransform($scale,$scale)
    $g.Clear([Drawing.ColorTranslator]::FromHtml('#103c35'))
    $sun = New-Object Drawing.SolidBrush([Drawing.ColorTranslator]::FromHtml('#ffdf91'))
    $pen = New-Object Drawing.Pen([Drawing.ColorTranslator]::FromHtml('#92edb7'),4)
    $g.FillPie($sun,25,28,50,50,180,180)
    $g.DrawLine($pen,17,59,83,59)
    $g.DrawLine($pen,28,68,72,68)
    $g.DrawLine($pen,42,77,58,77)
    $bitmap.Save((Join-Path $publicDirectory "icon-$size.png"),[Drawing.Imaging.ImageFormat]::Png)
    $g.Dispose()
    $bitmap.Dispose()
    $sun.Dispose()
    $pen.Dispose()
}
if ($StageOnly) {
    Write-Host "Local build ready: $publicDirectory. Nothing published."
    return
}

Push-Location $projectDirectory
$proxyNames = @("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
$savedProxies = @{}
foreach ($name in $proxyNames) {
    $value = [Environment]::GetEnvironmentVariable($name, "Process")
    if ($value -match '^https?://(127\.0\.0\.1|localhost):9/?$') {
        $savedProxies[$name] = $value
        Remove-Item -LiteralPath "Env:$name" -ErrorAction SilentlyContinue
    }
}

try {
    firebase deploy --project $ProjectId --only "hosting,firestore:rules"
    if ($LASTEXITCODE -ne 0) {
        throw "Firebase deployment failed with exit code $LASTEXITCODE."
    }
    $state = Join-Path $projectDirectory '.alarm-state'
    New-Item -ItemType Directory -Path $state -Force | Out-Null
    New-Item -ItemType File -Path (Join-Path $state 'dashboard-v2') -Force | Out-Null
    & (Join-Path $projectDirectory 'restart_agent.ps1')
}
finally {
    Pop-Location
    foreach ($name in $savedProxies.Keys) {
        [Environment]::SetEnvironmentVariable($name, $savedProxies[$name], "Process")
    }
}
