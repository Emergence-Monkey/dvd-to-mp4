# Safely tidy verified finished raw .mkv / .mkv.bonus files.
# Dry-run by default; pass -Execute to delete.
# Never deletes disc-info.txt, .rip-complete, JSON, NFO, posters, CSVs, or logs.

param(
    [switch]$Execute,
    [int]$MinMp4MB = 100
)

$ScriptDir = $PSScriptRoot
$ConfigPath = Join-Path $ScriptDir "config.json"
$Config = $null
if (Test-Path $ConfigPath) {
    try { $Config = Get-Content -Path $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json } catch {}
}
$Root = if ($env:DVD_TO_MP4_ROOT) {
    $env:DVD_TO_MP4_ROOT
} elseif ($Config -and -not [string]::IsNullOrWhiteSpace([string]$Config.root_dir)) {
    [string]$Config.root_dir
} else {
    $ScriptDir
}
$RawRoot = Join-Path $Root "raw"
$Mp4Root = Join-Path $Root "mp4"

if (-not (Test-Path $RawRoot)) {
    Write-Host "No raw folder at $RawRoot" -ForegroundColor Yellow
    exit 0
}

$activeCmds = @()
try {
    $procs = Get-CimInstance Win32_Process -Filter "Name='makemkvcon64.exe' OR Name='HandBrakeCLI.exe'" -ErrorAction SilentlyContinue
    foreach ($p in $procs) {
        if ($p.CommandLine) { $activeCmds += $p.CommandLine }
    }
} catch {}

$candidates = @()
$totalBytes = [int64]0

foreach ($dir in (Get-ChildItem -Path $RawRoot -Directory | Sort-Object Name)) {
    $slug = $dir.Name
    $mp4Path = Join-Path $Mp4Root "${slug}.mp4"
    $ripDone = Test-Path (Join-Path $dir.FullName ".rip-complete")
    $mp4Ok = (Test-Path $mp4Path) -and ((Get-Item $mp4Path).Length -gt ($MinMp4MB * 1MB))

    if (-not ($ripDone -and $mp4Ok)) { continue }

    $busy = $false
    foreach ($cmd in $activeCmds) {
        if ($cmd -like "*\$slug*" -or $cmd -like "*$($dir.FullName)*") {
            $busy = $true
            break
        }
    }
    if ($busy) {
        Write-Host "SKIP (in use): $slug" -ForegroundColor DarkYellow
        continue
    }

    $mkvs = @(Get-ChildItem -Path $dir.FullName -File | Where-Object { $_.Extension -eq ".mkv" -or $_.Name.EndsWith(".mkv.bonus") })
    foreach ($f in $mkvs) {
        $candidates += $f
        $totalBytes += $f.Length
    }
}

$totalGB = [math]::Round(($totalBytes / 1GB), 2)
if ($candidates.Count -eq 0) {
    Write-Host "Nothing to tidy (0 verified finished raw MKV files)." -ForegroundColor Green
    exit 0
}

if (-not $Execute) {
    Write-Host "DRY RUN: would delete $($candidates.Count) raw MKV file(s) ($totalGB GB). Pass -Execute to delete." -ForegroundColor Cyan
    foreach ($f in $candidates) {
        $gb = [math]::Round(($f.Length / 1GB), 2)
        Write-Host "  $($f.Directory.Name)\$($f.Name) ($gb GB)"
    }
    exit 0
}

foreach ($f in $candidates) {
    Remove-Item -Path $f.FullName -Force -ErrorAction Stop
}
Write-Host "CLEANED: deleted $($candidates.Count) raw MKV file(s), freed $totalGB GB." -ForegroundColor Green

$py = (Get-Command python -ErrorAction SilentlyContinue).Source
$logScript = Join-Path $ScriptDir "update-log.py"
if ($py -and (Test-Path $logScript)) {
    & $py $logScript --event "CLEAN OK : deleted $($candidates.Count) verified finished raw MKV file(s), freed $totalGB GB" | Out-Null
}
