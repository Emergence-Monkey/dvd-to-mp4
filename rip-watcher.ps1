# Automated MakeMKV DVD Ripper Watcher
# Drop a DVD in and close the tray. Picks the widescreen main feature (40+ min,
# falling back to 15+ min only when no read errors occurred), logs the result,
# plays optional TTS cue + Windows balloon toast, ejects, and chains HandBrake encoding.
# Press Ctrl+C to stop.

param(
    [switch]$Once,
    [switch]$ChainEncode = $true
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
$MinFeatureSec = if ($Config -and $Config.min_feature_seconds) { [int]$Config.min_feature_seconds } else { 2400 }
$TtsCmd = if ($env:DVD_TO_MP4_TTS_CMD) { $env:DVD_TO_MP4_TTS_CMD } elseif ($Config -and $Config.tts_command) { [string]$Config.tts_command } else { "" }
$TtsArgsPrefix = if ($Config -and $Config.tts_args_prefix) { @($Config.tts_args_prefix | ForEach-Object { [string]$_ }) } else { @() }

$RawRoot = Join-Path $Root "raw"
$Mp4Root = Join-Path $Root "mp4"
$LogFile = Join-Path $Root "rip-log.csv"
$LiveRipJson = Join-Path $Root "live-rip.json"
$LastRippedFile = Join-Path $Root "last-ripped.txt"
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

if (-not (Test-Path $MakeMKV)) {
    Write-Host "ERROR: makemkvcon64.exe not found at $MakeMKV" -ForegroundColor Red
    exit 1
}

New-Item -ItemType Directory -Force -Path $RawRoot | Out-Null
New-Item -ItemType Directory -Force -Path $Mp4Root | Out-Null
if (-not (Test-Path $LogFile)) {
    [System.IO.File]::WriteAllText($LogFile, "Timestamp,DiscLabel,Status,Files,SizeGB,Folder`r`n", $Utf8NoBom)
}

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

function Write-JsonAtomic {
    param([string]$Path, [string]$Content)
    $tmp = "$Path.tmp"
    try {
        [System.IO.File]::WriteAllText($tmp, $Content, $Utf8NoBom)
        Move-Item -Path $tmp -Destination $Path -Force -ErrorAction Stop
    } catch {
        Remove-Item -Path $tmp -Force -ErrorAction SilentlyContinue
    }
}

function Format-SpokenTitle {
    param([string]$Title, [switch]$StripMediaTags)
    $t = ($Title -replace '_', ' ').Trim()
    if ($StripMediaTags) {
        $t = [regex]::Replace($t, '\b(?:16X9|4X3|WS|FS|WIDESCREEN|FULLSCREEN|UNRATED|SE|CE|DC|EXTENDED|DISC\s*\d+|D\d+)\b', ' ', 'IgnoreCase')
    }
    $t = ($t -replace '\s+', ' ').Trim()
    if (-not $t) { return "This disc" }
    if ($t -cmatch '[A-Z]' -and $t -cnotmatch '[a-z]') {
        $small = @('a','an','and','as','at','but','by','for','from','in','nor','of','on','or','the','to','with')
        $words = $t -split '\s+'
        $out = for ($i = 0; $i -lt $words.Count; $i++) {
            $lw = $words[$i].ToLowerInvariant()
            if ($i -gt 0 -and ($small -contains $lw)) { $lw }
            elseif ($lw -match '^\d+(?:st|nd|rd|th)$') { $lw }
            else { $lw.Substring(0,1).ToUpperInvariant() + $lw.Substring(1) }
        }
        $t = $out -join ' '
    }
    $t = [regex]::Replace($t, '\bI,\s+([A-Z][a-z]+)\b', 'I $1')
    $t = [regex]::Replace($t, ':\s+', ', ')
    $t = $t.TrimEnd('!', '?', ' ')
    return (($t -replace '\s+', ' ').Trim())
}

function Format-WinArg {
    param([string]$Value)
    if ($null -eq $Value -or $Value -eq "") { return '""' }
    if ($Value -notmatch '[\s"]') { return $Value }
    $escaped = [regex]::Replace($Value, '(\\*)"', '$1$1\"')
    $escaped = [regex]::Replace($escaped, '(\\+)$', '$1$1')
    return '"' + $escaped + '"'
}

function Invoke-TtsCue {
    param([string]$Message, [bool]$Wait = $false)
    if (-not $TtsCmd) { return $false }
    try {
        $exe = if (Test-Path $TtsCmd) { $TtsCmd } else { (Get-Command $TtsCmd -ErrorAction SilentlyContinue).Source }
        if (-not $exe) { return $false }
        $argsList = @($TtsArgsPrefix | ForEach-Object { Format-WinArg $_ }) + @(Format-WinArg $Message)
        if ($Wait) {
            Start-Process -FilePath $exe -ArgumentList $argsList -WindowStyle Hidden -Wait | Out-Null
        } else {
            Start-Process -FilePath $exe -ArgumentList $argsList -WindowStyle Hidden | Out-Null
        }
        return $true
    } catch {}
    return $false
}

function Show-Notice {
    param([string]$Title, [string]$Message, [bool]$IsError = $false, [string]$VoiceMessage = "", [bool]$WaitVoice = $false)
    if ($VoiceMessage) {
        $null = Invoke-TtsCue -Message $VoiceMessage -Wait $WaitVoice
    }
    try {
        if ($IsError) {
            [console]::beep(440, 300)
            [console]::beep(330, 450)
        } else {
            [console]::beep(880, 200)
            [console]::beep(1175, 300)
        }
        $icon = New-Object System.Windows.Forms.NotifyIcon
        $icon.Icon = if ($IsError) { [System.Drawing.SystemIcons]::Error } else { [System.Drawing.SystemIcons]::Information }
        $icon.BalloonTipIcon = if ($IsError) { [System.Windows.Forms.ToolTipIcon]::Error } else { [System.Windows.Forms.ToolTipIcon]::Info }
        $icon.BalloonTipTitle = $Title
        $icon.BalloonTipText = $Message
        $icon.Visible = $true
        $icon.ShowBalloonTip(8000)
        Start-Sleep -Milliseconds 500
        $icon.Dispose()
    } catch {}
}

Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

public static class CdEject {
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

function Eject-Drive {
    param([string]$DriveId)
    $trimmed = $DriveId.TrimEnd('\')
    $devPath = if ($trimmed -like '\\.\*') { $trimmed } else { "\\.\$trimmed" }
    $ok = $false
    try { $ok = [CdEject]::Eject($devPath) } catch {}
    if (-not $ok) {
        try { $ok = [CdEject]::Eject("\\.\CdRom0") } catch {}
    }
    if (-not $ok -and $trimmed -match '^[A-Za-z]:$') {
        try {
            $sh = New-Object -ComObject Shell.Application
            $sh.Namespace(17).ParseName("$trimmed\").InvokeVerb("Eject")
            $ok = $true
        } catch {}
    }
    if (-not $ok) {
        Write-Host "Could not auto-eject $DriveId (open tray manually)." -ForegroundColor Yellow
    }
}

function Get-DiscInfoAndLabel {
    param([string]$DriveLetter, [object]$CdObj)
    $rawInfo = @()
    for ($attempt = 1; $attempt -le 2; $attempt++) {
        $tmpInfo = Join-Path $env:TEMP "makemkv_info_$([guid]::NewGuid().ToString('N')).txt"
        try {
            $proc = Start-Process -FilePath $MakeMKV -ArgumentList @("-r", "--minlength=120", "info", "disc:0") `
                -RedirectStandardOutput $tmpInfo -NoNewWindow -PassThru
            if ($proc.WaitForExit(180000)) {
                if (Test-Path $tmpInfo) {
                    $lines = @(Get-Content -Path $tmpInfo -ErrorAction SilentlyContinue)
                    if ($lines.Count -gt 0 -and ($lines -join "`n") -match 'CINFO:|TINFO:') {
                        $rawInfo = $lines
                        break
                    }
                }
                if ($attempt -lt 2) {
                    Write-Host "WARN: MakeMKV info scan returned empty output (attempt $attempt/2); retrying in 5s..." -ForegroundColor Yellow
                    Start-Sleep -Seconds 5
                }
            } else {
                Write-Host "WARN: MakeMKV info scan timed out after 180s (attempt $attempt/2)." -ForegroundColor Yellow
                try { $proc.Kill() } catch {}
                if ($attempt -lt 2) { Start-Sleep -Seconds 5 } else { Start-Sleep -Seconds 2 }
            }
        } catch {}
        finally {
            Remove-Item -Path $tmpInfo -Force -ErrorAction SilentlyContinue
        }
    }
    $infoText = $rawInfo -join "`n"

    $label = $null
    $hasLetter = ($DriveLetter -match '^[A-Za-z]:$')
    if ($infoText) {
        foreach ($code in @('CINFO:32,0,"([^"]+)"', 'CINFO:2,0,"([^"]+)"')) {
            $m = [regex]::Match($infoText, $code)
            if ($m.Success -and -not [string]::IsNullOrWhiteSpace($m.Groups[1].Value)) {
                $label = $m.Groups[1].Value.Trim()
                break
            }
        }
    }
    if (-not $label -and $hasLetter) {
        try {
            $ld = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='$DriveLetter'" -ErrorAction SilentlyContinue
            if ($ld -and -not [string]::IsNullOrWhiteSpace($ld.VolumeName)) { $label = $ld.VolumeName.Trim() }
        } catch {}
    }
    if (-not $label -and $CdObj -and -not [string]::IsNullOrWhiteSpace($CdObj.VolumeName)) {
        $label = $CdObj.VolumeName.Trim()
    }
    if (-not $label) {
        try {
            if ($hasLetter) {
                $vol = Get-Volume -DriveLetter $DriveLetter.TrimEnd(':') -ErrorAction SilentlyContinue
            } else {
                $vol = Get-Volume -ErrorAction SilentlyContinue | Where-Object { $_.DriveType -eq 'CD-ROM' } | Select-Object -First 1
            }
            if ($vol -and -not [string]::IsNullOrWhiteSpace($vol.FileSystemLabel)) { $label = $vol.FileSystemLabel.Trim() }
        } catch {}
    }
    if (-not $label) { $label = "UNNAMED_DISC" }
    return @{ Label = $label; RawInfo = $infoText }
}

function Select-BestTitleId {
    param([string]$InfoText, [int]$MinSeconds = 2400)
    if (-not $InfoText) { return $null }
    $titles = @{}
    foreach ($line in ($InfoText -split "`r?`n")) {
        if ($line -match '^TINFO:(\d+),9,0,"(\d+):(\d+):(\d+)"') {
            $id = [int]$Matches[1]
            $sec = ([int]$Matches[2] * 3600) + ([int]$Matches[3] * 60) + [int]$Matches[4]
            if (-not $titles.ContainsKey($id)) { $titles[$id] = [pscustomobject]@{ Id = $id; Sec = 0; Aspect = "" } }
            $titles[$id].Sec = $sec
        } elseif ($line -match '^SINFO:(\d+),0,20,0,"([^"]+)"') {
            $id = [int]$Matches[1]
            if (-not $titles.ContainsKey($id)) { $titles[$id] = [pscustomobject]@{ Id = $id; Sec = 0; Aspect = "" } }
            $titles[$id].Aspect = $Matches[2].Trim()
        }
    }
    $cands = @($titles.Values | Where-Object { $_.Sec -ge $MinSeconds })
    if ($cands.Count -eq 0) { return $null }
    if ($cands.Count -eq 1) { return @{ Id = "all"; Count = 1; MinLen = $MinSeconds } }
    $maxSec = ($cands | Measure-Object -Property Sec -Maximum).Maximum
    $features = @($cands | Where-Object { $_.Sec -ge ($maxSec - 300) })
    $wide = @($features | Where-Object { $_.Aspect -eq "16:9" } | Sort-Object { -$_.Sec })
    if ($wide.Count -gt 0) { return @{ Id = "$($wide[0].Id)"; Count = $cands.Count; MinLen = 120 } }
    $best = $features | Sort-Object { -$_.Sec } | Select-Object -First 1
    return @{ Id = "$($best.Id)"; Count = $cands.Count; MinLen = 120 }
}

function Get-SafeFolderName {
    param([string]$Label)
    if ([string]::IsNullOrWhiteSpace($Label)) { $Label = "UNNAMED_DISC" }
    $clean = ($Label -replace '[\\/:*?"<>|]', '_').Trim()
    $candidate = Join-Path $RawRoot $clean
    $n = 2
    while (Test-Path $candidate) {
        $candidate = Join-Path $RawRoot "${clean}_${n}"
        $n++
    }
    return $candidate
}

Write-Host "=== dvd-to-mp4 Auto-Ripper Ready ===" -ForegroundColor Cyan
Write-Host "Output folder: $RawRoot"
Write-Host "Close MakeMKV GUI if open so it does not compete for the drive."
Write-Host "Insert a DVD and close the tray. Press Ctrl+C to stop.`n"

while ($true) {
    $cd = Get-CimInstance Win32_CDROMDrive | Select-Object -First 1
    if (-not $cd) {
        Write-Host "Waiting for optical drive..." -ForegroundColor DarkGray
        Start-Sleep -Seconds 5
        continue
    }
    if (-not $cd.MediaLoaded) {
        Start-Sleep -Seconds 3
        continue
    }

    $driveLetter = $cd.Drive
    $discMeta = Get-DiscInfoAndLabel -DriveLetter $driveLetter -CdObj $cd
    $label = $discMeta.Label

    $lastLabel = if (Test-Path $LastRippedFile) { (Get-Content -Path $LastRippedFile -Raw -ErrorAction SilentlyContinue).Trim() } else { "" }
    if (-not $discMeta.RawInfo -and $lastLabel -and $label -eq $lastLabel) {
        Write-Host "WARN: Ambiguous label '$label' matches last ripped disc and TOC scan timed out. Waiting for tray swap..." -ForegroundColor Yellow
        Start-Sleep -Seconds 5
        continue
    }

    $outDir = Get-SafeFolderName -Label $label
    New-Item -ItemType Directory -Force -Path $outDir | Out-Null
    if ($discMeta.RawInfo) {
        [System.IO.File]::WriteAllText((Join-Path $outDir "disc-info.txt"), $discMeta.RawInfo, $Utf8NoBom)
    }

    $startTime = Get-Date
    $folderLeaf = Split-Path -Path $outDir -Leaf
    Write-Host "`n[$($startTime.ToString('HH:mm:ss'))] Disc detected in $driveLetter : $label" -ForegroundColor Green
    Write-Host "Ripping main feature ($MinFeatureSec+ sec) -> $outDir" -ForegroundColor Cyan

    $genericLabels = @("DVD_VIDEO", "DVD-VIDEO", "UNNAMED_DISC", "MOVIE", "VOLUME", "DISC", "DISK", "NEW")
    if ($genericLabels -notcontains $folderLeaf.ToUpper()) {
        try {
            $py = (Get-Command python -ErrorAction SilentlyContinue).Source
            $agentScript = Join-Path $ScriptDir "dvd-agent.py"
            if ($py -and (Test-Path $agentScript)) {
                Start-Process -FilePath $py -ArgumentList @((Format-WinArg $agentScript), "fetch", (Format-WinArg $folderLeaf)) -WindowStyle Hidden | Out-Null
            }
        } catch {}
    } else {
        Write-Host "Skipping auto-fetch for generic mastering label '$folderLeaf'." -ForegroundColor Yellow
    }

    function Invoke-MakeMkvRip {
        param([string[]]$MkvArgs, [string]$Slug)
        $lastWrite = [datetime]::MinValue
        $sawMediaError = $false
        $mkvFull = @("-r", "--messages=-stdout", "--progress=-same") + $MkvArgs
        & $MakeMKV @mkvFull 2>&1 | ForEach-Object {
            $ln = "$_"
            if ($ln -match 'MEDIUM ERROR|UNRECOVERED READ ERROR|Scsi error') {
                $sawMediaError = $true
            }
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
                        Write-JsonAtomic -Path $LiveRipJson -Content $payload
                    }
                }
            } elseif ($ln -match '^MSG:\d+,\d+,\d+,"([^"]*)"') {
                Write-Host $Matches[1]
            } elseif ($ln -match '^PRGT:\d+,\d+,"([^"]*)"') {
                Write-Host "[MakeMKV] $($Matches[1])" -ForegroundColor DarkGray
            }
        }
        $code = $LASTEXITCODE
        Remove-Item -Path $LiveRipJson -Force -ErrorAction SilentlyContinue
        return @{ ExitCode = $code; SawMediaError = $sawMediaError }
    }

    $bestPick = Select-BestTitleId -InfoText $discMeta.RawInfo -MinSeconds $MinFeatureSec
    if ($bestPick -and $bestPick.Id -ne "all") {
        Write-Host "Selected single main feature title #$($bestPick.Id) of $($bestPick.Count) long titles (--minlength=$($bestPick.MinLen))" -ForegroundColor Cyan
        $res = Invoke-MakeMkvRip -MkvArgs @("mkv", "disc:0", $bestPick.Id, "$outDir", "--minlength=$($bestPick.MinLen)") -Slug $folderLeaf
    } else {
        $res = Invoke-MakeMkvRip -MkvArgs @("mkv", "disc:0", "all", "$outDir", "--minlength=$MinFeatureSec") -Slug $folderLeaf
    }
    $exitCode = $res.ExitCode
    $mkvs = @(Get-ChildItem -Path $outDir -Filter "*.mkv" -ErrorAction SilentlyContinue)

    # Fallback for TV/short discs ONLY when no read errors occurred
    if ($mkvs.Count -eq 0 -and $exitCode -eq 0 -and -not $res.SawMediaError) {
        Write-Host "No 40+ min title found. Retrying with 15+ min threshold (TV/short disc)..." -ForegroundColor Yellow
        $res = Invoke-MakeMkvRip -MkvArgs @("mkv", "disc:0", "all", "$outDir", "--minlength=900") -Slug $folderLeaf
        $exitCode = $res.ExitCode
        $mkvs = @(Get-ChildItem -Path $outDir -Filter "*.mkv" -ErrorAction SilentlyContinue)
    }

    $totalGB = [math]::Round((($mkvs | Measure-Object Length -Sum).Sum / 1GB), 2)
    $elapsed = [math]::Round(((Get-Date) - $startTime).TotalMinutes, 1)

    $spokenLabel = ($label -replace '_', ' ').Trim()
    $hasMetaTitle = $false
    $metaJsonPath = Join-Path $Mp4Root "${folderLeaf}.json"
    if (Test-Path $metaJsonPath) {
        try {
            $metaObj = Get-Content -Path $metaJsonPath -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($metaObj -and -not [string]::IsNullOrWhiteSpace($metaObj.title)) {
                $spokenLabel = $metaObj.title.Trim()
                $hasMetaTitle = $true
            }
        } catch {}
    }
    $voiceTitle = Format-SpokenTitle -Title $spokenLabel -StripMediaTags:(-not $hasMetaTitle)

    if ($mkvs.Count -gt 0 -and -not $res.SawMediaError) {
        $status = "OK"
        [System.IO.File]::WriteAllText((Join-Path $outDir ".rip-complete"), (Get-Date).ToString("o"), $Utf8NoBom)
        [System.IO.File]::WriteAllText($LastRippedFile, $label, $Utf8NoBom)
        Write-Host "`nDONE: $label ($spokenLabel) -> $($mkvs.Count) file(s), $totalGB GB in $elapsed min." -ForegroundColor Green
        Show-Notice -Title "DVD Rip Done: $spokenLabel" -Message "Saved $($mkvs.Count) file(s) ($totalGB GB) in $elapsed min. Swap next disc!" -VoiceMessage "All done ripping $voiceTitle. You can swap in the next disc." -WaitVoice ([bool]$Once)
    } else {
        $status = if ($res.SawMediaError) { "FAILED (read error, exit $exitCode)" } else { "FAILED (exit $exitCode)" }
        Write-Host "`nFAILED: $label ($spokenLabel) -> $status." -ForegroundColor Red
        $remaining = @(Get-ChildItem -Path $outDir -Force -ErrorAction SilentlyContinue)
        if ($remaining.Count -eq 0) {
            Remove-Item -Path $outDir -Force -ErrorAction SilentlyContinue
        }
        Show-Notice -Title "DVD Rip FAILED: $spokenLabel" -Message "Check console output, then wipe or retry disc." -IsError $true -VoiceMessage "Heads up, $voiceTitle failed to rip. Go ahead and check the drive." -WaitVoice ([bool]$Once)
    }

    $ts = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    "$ts,`"$label`",$status,$($mkvs.Count),$totalGB,`"$outDir`"" | Add-Content -Path $LogFile -Encoding UTF8

    Write-Host "Ejecting $driveLetter... Swap in the next DVD and close the tray." -ForegroundColor Cyan
    Eject-Drive -DriveId $driveLetter

    try {
        $py = (Get-Command python -ErrorAction SilentlyContinue).Source
        $catScript = Join-Path $ScriptDir "build-catalog.py"
        $logScript = Join-Path $ScriptDir "update-log.py"
        $agentScript = Join-Path $ScriptDir "dvd-agent.py"
        if ($py -and (Test-Path $catScript)) { & $py $catScript | Out-Null }
        if ($py -and (Test-Path $logScript)) { & $py $logScript --event "RIP $status : $label ($($mkvs.Count) file(s), $totalGB GB in $elapsed min)" | Out-Null }
        if ($py -and (Test-Path $agentScript)) {
            Start-Process -FilePath $py -ArgumentList @(
                (Format-WinArg $agentScript), "supervise", (Format-WinArg $folderLeaf),
                "--phase", "rip", "--status", (Format-WinArg $status),
                "--detail", (Format-WinArg "$($mkvs.Count) file(s), $totalGB GB in $elapsed min")
            ) -WindowStyle Hidden | Out-Null
        }
    } catch {}

    if ($ChainEncode -and $status -eq "OK") {
        $encScript = Join-Path $ScriptDir "encode-batch.ps1"
        if (Test-Path $encScript) {
            Write-Host "Chaining encode-batch.ps1 -OnlyFolder $folderLeaf (detached)..." -ForegroundColor Cyan
            Start-Process -FilePath "powershell.exe" `
                -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", (Format-WinArg $encScript), "-OnlyFolder", (Format-WinArg $folderLeaf)) `
                -WindowStyle Hidden | Out-Null
        }
    }

    if ($Once) {
        Write-Host "ONCE_COMPLETE: $label | $status | $($mkvs.Count) file(s) | $totalGB GB | $elapsed min | $outDir" -ForegroundColor Magenta
        break
    }

    while ($true) {
        Start-Sleep -Seconds 3
        $check = Get-CimInstance Win32_CDROMDrive | Select-Object -First 1
        if (-not $check -or -not $check.MediaLoaded) { break }
    }
    Write-Host "Drive empty. Waiting for next disc..." -ForegroundColor DarkGray
}
