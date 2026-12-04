<#
Show the latest dev-integration branch on localhost:5173 / 8000 (#690).

  powershell -ExecutionPolicy Bypass -File scripts/refresh-local.ps1                 dev-integration (the default)
  powershell -ExecutionPolicy Bypass -File scripts/refresh-local.ps1 -Branch main    or any other branch

Run it after work is merged into dev-integration. In D:\machine learning\swingtrademl-main-local it:
  1. sets the app\ checkout to the branch's latest commit on GitHub;
  2. makes sure compose.override.yml is there, so the containers run the code from app\ (no rebuild);
  3. rebuilds the images only if a package list changed (slow: ~25 minutes on this connection);
  4. stops the API, applies the branch's migrations to main-local's database, and starts everything again.
Local only and paper only. main-local's own compose.yml (with its settings) is never changed.
#>
param([string]$Branch = 'dev-integration')

$ErrorActionPreference = 'Stop'
$mainLocal = 'D:\machine learning\swingtrademl-main-local'
if ($env:STML_MAIN_LOCAL) { $mainLocal = $env:STML_MAIN_LOCAL }
$app = Join-Path $mainLocal 'app'
$stateFile = Join-Path $mainLocal 'refresh-local-state.json'
$started = Get-Date

function Invoke-Checked([string]$what, [scriptblock]$cmd) {
    & $cmd
    if ($LASTEXITCODE -ne 0) { throw "$what failed (exit $LASTEXITCODE)" }
}

function Get-DepsHash([string]$root) {
    $files = 'backend\pyproject.toml', 'backend\constraints.txt', 'frontend\package.json', 'frontend\package-lock.json'
    $parts = foreach ($f in $files) {
        $p = Join-Path $root $f
        if (Test-Path $p) { (Get-FileHash -Algorithm SHA256 $p).Hash } else { 'missing' }
    }
    return ($parts -join '-')
}

function Wait-Http([string]$url, [int]$seconds) {
    $deadline = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $deadline) {
        try { if ((Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 $url).StatusCode -eq 200) { return $true } } catch { }
        Start-Sleep -Seconds 5
    }
    return $false
}

docker info *> $null
if ($LASTEXITCODE -ne 0) { throw 'Docker is not running. Start Docker Desktop and try again.' }
if (-not (Test-Path (Join-Path $app '.git'))) { throw "$app is not a git checkout." }
if ((git -C $app status --porcelain --untracked-files=no)) { throw "$app has local changes; refusing to overwrite them." }

# 1. The branch's latest commit.
$before = (git -C $app rev-parse --short HEAD)
Invoke-Checked 'git fetch' { git -C $app fetch -q origin $Branch }
Invoke-Checked 'git checkout' { git -C $app checkout -q --detach --force "origin/$Branch" }
$after = (git -C $app rev-parse --short HEAD)
Write-Host "localhost code: $before -> $after ($Branch)  $((git -C $app log -1 --format=%s))" -ForegroundColor Cyan

# 2. The override that mounts app\ into the containers.
$override = Join-Path $mainLocal 'compose.override.yml'
$template = Join-Path $PSScriptRoot 'local\main-local.override.yml'
if (-not (Test-Path $override) -or ((Get-FileHash $override).Hash -ne (Get-FileHash $template).Hash)) {
    Copy-Item $template $override -Force
    Write-Host 'Installed compose.override.yml (the containers run the code from app\).'
}

# 3. Rebuild only when a package list changed. The first run records the current lists without rebuilding.
$deps = Get-DepsHash $app
$recorded = $null
if (Test-Path $stateFile) { $recorded = (Get-Content $stateFile -Raw | ConvertFrom-Json).deps }
Push-Location $mainLocal
try {
    if ($recorded -and $recorded -ne $deps) {
        Write-Host 'Package lists changed: rebuilding the API image (slow, ~25 minutes).' -ForegroundColor Yellow
        Invoke-Checked 'docker compose build api' { docker compose build --quiet api }
    }
    @{ deps = $deps } | ConvertTo-Json | Set-Content -Encoding UTF8 $stateFile

    # The screens image is rebuilt every time: its packages are cached, so only the app's own files are copied in
    # (about a minute). Mounting them instead made every page take 40-60 seconds on Docker for Windows.
    Write-Host 'Rebuilding the screens (about a minute)...'
    Invoke-Checked 'docker compose build frontend' { docker compose build --quiet frontend }

    # 4. Migrations with the API stopped, then start on the new code.
    Invoke-Checked 'stop api' { docker compose stop api }
    Invoke-Checked 'alembic upgrade' { docker compose run --rm --no-deps api python -m alembic upgrade head }
    Invoke-Checked 'docker compose up' { docker compose up -d --no-build --force-recreate frontend }
    # One fresh start on the new code (an up followed by a restart started the API twice: ~5 extra minutes).
    Invoke-Checked 'docker compose up api' { docker compose up -d --no-build --force-recreate api }
} finally {
    Pop-Location
}

Write-Host 'Waiting for the API to start...'
if (-not (Wait-Http 'http://localhost:8000/api/v1/health' 900)) {
    throw "The API did not answer within 15 minutes:  cd '$mainLocal'; docker compose logs api"
}
if (-not (Wait-Http 'http://localhost:5173/' 180)) {
    Write-Warning "The screens did not answer within 3 minutes:  cd '$mainLocal'; docker compose logs frontend"
}
$took = [int]((Get-Date) - $started).TotalSeconds
Write-Host ''
Write-Host "localhost shows $Branch $after (ready in $([int]($took / 60)) min $($took % 60) s)." -ForegroundColor Green
Write-Host '  screens  http://localhost:5173'
Write-Host '  API      http://localhost:8000/api/v1/health'
