# Lightweight event sentinel for continuous rip-watcher.ps1.
# Exits the instant a new disc starts ripping (live-rip.json slug changes)
# or finishes (rip-log.csv grows), without touching the optical drive.

param(
    [int]$TimeoutSeconds = 3600,
    [int]$PollSeconds = 3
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
$LiveRip = Join-Path $Root "live-rip.json"
$RipLog = Join-Path $Root "rip-log.csv"

function Get-CurrentRipSlug {
    if (-not (Test-Path $LiveRip)) { return "" }
    try {
        $j = Get-Content -Path $LiveRip -Raw -Encoding UTF8 -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
        if ($j -and $j.slug) { return [string]$j.slug }
    } catch {}
    return ""
}

function Get-LogLength {
    if (-not (Test-Path $RipLog)) { return 0 }
    try { return (Get-Item -Path $RipLog -ErrorAction Stop).Length } catch { return 0 }
}

$startSlug = Get-CurrentRipSlug
$startLogLen = Get-LogLength
$deadline = (Get-Date).AddSeconds($TimeoutSeconds)

Write-Host "WAIT_START: slug='$startSlug' logLen=$startLogLen"

while ((Get-Date) -lt $deadline) {
    Start-Sleep -Seconds $PollSeconds
    $curLogLen = Get-LogLength
    if ($curLogLen -gt $startLogLen) {
        $lastLine = ""
        try { $lastLine = (Get-Content -Path $RipLog -Tail 1 -ErrorAction SilentlyContinue) } catch {}
        Write-Host "EVENT: RIP_FINISHED | $lastLine"
        exit 0
    }
    $curSlug = Get-CurrentRipSlug
    if ($curSlug -and $curSlug -ne $startSlug) {
        Write-Host "EVENT: RIP_STARTED | slug=$curSlug"
        exit 0
    }
}

Write-Host "EVENT: TIMEOUT"
exit 0
