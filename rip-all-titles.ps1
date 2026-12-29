# Single-pass MakeMKV ripper for double-feature / multi-title DVDs (no mid-disc ejection).

param(
    [Parameter(Mandatory = $true)][string]$Slug,
    [string]$VoiceTitle = "",
    [int]$MinLength = 2400
)

$ErrorActionPreference = "Continue"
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

$MakeMKV = if ($Config -and $Config.makemkv_path) { [string]$Config.makemkv_path } else { "C:\Program Files (x86)\MakeMKV\makemkvcon64.exe" }
$TtsCmd = if ($env:DVD_TO_MP4_TTS_CMD) { $env:DVD_TO_MP4_TTS_CMD } elseif ($Config -and $Config.tts_command) { [string]$Config.tts_command } else { "" }
$TtsArgsPrefix = if ($Config -and $Config.tts_args_prefix) { @($Config.tts_args_prefix | ForEach-Object { [string]$_ }) } else { @() }

$RawRoot = Join-Path $Root "raw"
$OutDir = Join-Path $RawRoot $Slug
$LogFile = Join-Path $Root "rip-log.csv"
$LiveRipJson = Join-Path $Root "live-rip.json"
$LastRippedFile = Join-Path $Root "last-ripped.txt"
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
Get-ChildItem -Path $OutDir -Filter "*.mkv" -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue

Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;
public static class CdEjectDual {
    const uint GENERIC_READ = 0x80000000;
    const uint FILE_SHARE_READ = 1;
    const uint FILE_SHARE_WRITE = 2;
    const uint OPEN_EXISTING = 3;
    const uint IOCTL_STORAGE_EJECT_MEDIA = 0x2D4808;
    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Auto)]
    static extern SafeFileHandle CreateFile(string lpFileName, uint dwDesiredAccess, uint dwShareMode,
        IntPtr lpSecurityAttributes, uint dwCreationDisposition, uint dwFlagsAndAttributes, IntPtr hTemplateFile);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool DeviceIoControl(SafeFileHandle hDevice, uint dwIoControlCode, IntPtr lpInBuffer,
        uint nInBufferSize, IntPtr lpOutBuffer, uint nOutBufferSize, out uint lpBytesReturned, IntPtr lpOverlapped);
    public static bool Eject(string devicePath) {
        using (var h = CreateFile(devicePath, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
            IntPtr.Zero, OPEN_EXISTING, 0, IntPtr.Zero)) {
            if (h.IsInvalid) return false;
            uint bytesReturned;
            return DeviceIoControl(h, IOCTL_STORAGE_EJECT_MEDIA, IntPtr.Zero, 0, IntPtr.Zero, 0, out bytesReturned, IntPtr.Zero);
        }
    }
}
"@ -ErrorAction SilentlyContinue

function Format-WinArg {
    param([string]$Value)
    if ($null -eq $Value -or $Value -eq "") { return '""' }
    if ($Value -notmatch '[\s"]') { return $Value }
    $escaped = [regex]::Replace($Value, '(\\*)"', '$1$1\"')
    $escaped = [regex]::Replace($escaped, '(\\+)$', '$1$1')
    return '"' + $escaped + '"'
}

function Invoke-TtsCue {
    param([string]$Message)
    if (-not $TtsCmd) { return $false }
    try {
        $exe = if (Test-Path $TtsCmd) { $TtsCmd } else { (Get-Command $TtsCmd -ErrorAction SilentlyContinue).Source }
        if (-not $exe) { return $false }
        $argsList = @($TtsArgsPrefix | ForEach-Object { Format-WinArg $_ }) + @(Format-WinArg $Message)
        Start-Process -FilePath $exe -ArgumentList $argsList -WindowStyle Hidden -Wait | Out-Null
        return $true
    } catch {}
    return $false
}

$startTime = Get-Date
$spoken = if ($VoiceTitle) { $VoiceTitle } else { ($Slug -replace '_', ' ').Trim() }
Write-Host "[$($startTime.ToString('HH:mm:ss'))] Ripping ALL titles >= ${MinLength}s -> $OutDir" -ForegroundColor Cyan

$lastWrite = [datetime]::MinValue
$mkvFull = @("-r", "--messages=-stdout", "--progress=-same", "mkv", "disc:0", "all", "$OutDir", "--minlength=$MinLength")
& $MakeMKV @mkvFull 2>&1 | ForEach-Object {
    $ln = "$_"
    if ($ln -match '^PRGV:(\d+),(\d+),(\d+)') {
        $cur = [double]$Matches[1]
        $tot = [double]$Matches[2]
        $max = [double]$Matches[3]
        if ($max -gt 0) {
            $now = Get-Date
            if (($now - $lastWrite).TotalSeconds -ge 2) {
                $lastWrite = $now
                $pctCur = [math]::Round(($cur / $max) * 100, 1)
                $pctTot = [math]::Round(($tot / $max) * 100, 1)
                $payload = @{
                    slug = $Slug
                    pct = [math]::Min(100, [math]::Max($pctTot, $pctCur))
                    pct_total = $pctTot
                    pct_step = $pctCur
                    updated = $now.ToString("o")
                } | ConvertTo-Json -Compress
                $tmp = "$LiveRipJson.tmp"
                try {
                    [System.IO.File]::WriteAllText($tmp, $payload, $Utf8NoBom)
                    Move-Item -Path $tmp -Destination $LiveRipJson -Force -ErrorAction Stop
                } catch {
                    Remove-Item -Path $tmp -Force -ErrorAction SilentlyContinue
                }
            }
        }
    } elseif ($ln -match '^MSG:\d+,\d+,\d+,"([^"]*)"') {
        Write-Host $Matches[1]
    } elseif ($ln -match '^PRGT:\d+,\d+,"([^"]*)"') {
        Write-Host "[MakeMKV] $($Matches[1])" -ForegroundColor DarkGray
    }
}
$exitCode = $LASTEXITCODE
Remove-Item -Path $LiveRipJson -Force -ErrorAction SilentlyContinue

$mkvs = @(Get-ChildItem -Path $OutDir -Filter "*.mkv" -ErrorAction SilentlyContinue)
$totalGB = [math]::Round((($mkvs | Measure-Object Length -Sum).Sum / 1GB), 2)
$elapsed = [math]::Round(((Get-Date) - $startTime).TotalMinutes, 1)

if ($mkvs.Count -gt 0 -and $exitCode -eq 0) {
    $status = "OK"
    [System.IO.File]::WriteAllText((Join-Path $OutDir ".rip-complete"), (Get-Date).ToString("o"), $Utf8NoBom)
    [System.IO.File]::WriteAllText($LastRippedFile, $Slug, $Utf8NoBom)
    Write-Host "`nDONE: $Slug -> $($mkvs.Count) file(s), $totalGB GB in $elapsed min." -ForegroundColor Green
    $null = Invoke-TtsCue -Message "All done ripping $spoken. Both movies are saved, you can swap in the next disc."
} elseif ($mkvs.Count -gt 0) {
    $status = "PARTIAL (exit $exitCode)"
    Write-Host "`nPARTIAL: $Slug -> $($mkvs.Count) file(s), $totalGB GB in $elapsed min (exit $exitCode)." -ForegroundColor Yellow
    $null = Invoke-TtsCue -Message "Heads up, $spoken finished with a partial rip. Check the log."
} else {
    $status = "FAILED (exit $exitCode)"
    Write-Host "`nFAILED: $Slug (no MKV saved, exit $exitCode)." -ForegroundColor Red
    $null = Invoke-TtsCue -Message "Heads up, $spoken failed to rip. Go ahead and check the drive."
}

$ts = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
"$ts,`"$Slug`",$status,$($mkvs.Count),$totalGB,`"$OutDir`"" | Add-Content -Path $LogFile -Encoding UTF8

Write-Host "Ejecting drive..." -ForegroundColor Cyan
$null = [CdEjectDual]::Eject("\\.\CdRom0")

try {
    $py = (Get-Command python -ErrorAction SilentlyContinue).Source
    $catScript = Join-Path $ScriptDir "build-catalog.py"
    $logScript = Join-Path $ScriptDir "update-log.py"
    if ($py -and (Test-Path $catScript)) { & $py $catScript | Out-Null }
    if ($py -and (Test-Path $logScript)) { & $py $logScript --event "RIP $status : $Slug ($($mkvs.Count) file(s), $totalGB GB in $elapsed min)" | Out-Null }
} catch {}

Write-Host "DUAL_COMPLETE: $Slug | $status | $($mkvs.Count) file(s) | $totalGB GB | $elapsed min | $OutDir" -ForegroundColor Magenta
