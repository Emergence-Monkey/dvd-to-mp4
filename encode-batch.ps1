# Batch-encodes raw DVD MKVs in <root>\raw\<MOVIE>\*.mkv
# into 480p H.264 MP4s in <root>\mp4\<MOVIE>.mp4.
# English-native discs keep Track 1 non-commentary English only.
# Foreign / martial arts discs keep all non-commentary audio tracks (original + dub).

param(
    [switch]$Watch,
    [string]$OnlyFolder = "",
    [int]$PollSeconds = 15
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
$RawRoot = Join-Path $Root "raw"
$Mp4Root = Join-Path $Root "mp4"
$LogFile = Join-Path $Root "encode-log.csv"
$LiveEncJson = Join-Path $Root "live-encode.json"
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

$hb = (Get-Command HandBrakeCLI -ErrorAction SilentlyContinue).Source
if (-not $hb) {
    $candidates = @(
        "C:\Program Files\HandBrake\HandBrakeCLI.exe",
        "$env:LOCALAPPDATA\Microsoft\WinGet\Links\HandBrakeCLI.exe"
    )
    $hb = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $hb) {
    $pkgRoot = Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Packages"
    if (Test-Path $pkgRoot) {
        $hb = Get-ChildItem -Path $pkgRoot -Filter "HandBrakeCLI.exe" -Recurse -ErrorAction SilentlyContinue |
            Select-Object -ExpandProperty FullName -First 1
    }
}
if (-not $hb) {
    Write-Host "HandBrakeCLI not found. Install it with: winget install HandBrake.HandBrake.CLI" -ForegroundColor Red
    exit 1
}
Write-Host "Using HandBrakeCLI: $hb" -ForegroundColor DarkGray

New-Item -ItemType Directory -Force -Path $Mp4Root | Out-Null
if (-not (Test-Path $LogFile)) {
    [System.IO.File]::WriteAllText($LogFile, "Timestamp,Source,Output,Status,SizeMB,Minutes`r`n", $Utf8NoBom)
}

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

function Get-ActiveRipFolders {
    $folders = @()
    try {
        $procs = Get-CimInstance Win32_Process -Filter "Name='makemkvcon64.exe'" -ErrorAction SilentlyContinue
        foreach ($p in $procs) {
            if ($p.CommandLine) { $folders += $p.CommandLine }
        }
    } catch {}
    return $folders
}

function Test-FileLocked {
    param([string]$Path)
    try {
        $fs = [System.IO.File]::Open($Path, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::None)
        $fs.Close()
        return $false
    } catch {
        return $true
    }
}

function Invoke-EncodePass {
    $mkvs = @(Get-ChildItem -Path $RawRoot -Recurse -Filter "*.mkv" -ErrorAction SilentlyContinue | Sort-Object FullName)
    if ($OnlyFolder) {
        $mkvs = @($mkvs | Where-Object { $_.Directory.Name -eq $OnlyFolder })
    }
    if ($mkvs.Count -eq 0) {
        if (-not $Watch) { Write-Host "No .mkv files found under $RawRoot" -ForegroundColor Yellow }
        return 0
    }

    $activeCmds = Get-ActiveRipFolders
    $encoded = 0

    foreach ($mkv in $mkvs) {
        $folderPath = $mkv.Directory.FullName
        $folderName = $mkv.Directory.Name
        $siblings = @(Get-ChildItem -Path $folderPath -Filter "*.mkv" -ErrorAction SilentlyContinue)
        $outName = if ($siblings.Count -gt 1) { "${folderName}_$($mkv.BaseName).mp4" } else { "${folderName}.mp4" }
        $outPath = Join-Path $Mp4Root $outName

        if (Test-Path $outPath) {
            if (-not $Watch) { Write-Host "SKIP (already exists): $outName" -ForegroundColor DarkGray }
            continue
        }

        $isActiveFolder = $false
        foreach ($cmd in $activeCmds) {
            if ($cmd -like "*$folderPath*" -or $cmd -like "*\$folderName*") {
                $isActiveFolder = $true
                break
            }
        }
        if ($isActiveFolder -or (Test-FileLocked -Path $mkv.FullName)) {
            Write-Host "WAIT (rip still active): $($mkv.FullName)" -ForegroundColor DarkYellow
            continue
        }

        $scanOut = (& $hb --scan -i $mkv.FullName 2>&1) -join "`n"
        $audioTracks = @()
        $lines = $scanOut -split "`r?`n"
        $audioIdx = 0
        for ($i = 0; $i -lt $lines.Count; $i++) {
            if ($lines[$i] -match 'Stream #0:\d+\(([a-z]{2,3})\):\s*Audio:') {
                $audioIdx++
                $lang = $Matches[1].ToLower()
                $titleLine = ""
                for ($j = $i + 1; $j -le [math]::Min($i + 3, $lines.Count - 1); $j++) {
                    if ($lines[$j] -match '^\s*title\s*:\s*(.+)$') { $titleLine = $Matches[1].Trim(); break }
                    if ($lines[$j] -match '^\s*Stream #') { break }
                }
                $audioTracks += [pscustomobject]@{ Index = $audioIdx; Lang = $lang; Title = $titleLine }
            }
        }

        $nonComm = @($audioTracks | Where-Object { $_.Title -notmatch 'commentary|descriptive|narration|director' })
        $firstLang = if ($audioTracks.Count -gt 0) { $audioTracks[0].Lang } else { "" }
        $hasForeignOrig = ($firstLang -ne "" -and $firstLang -ne "eng") -or (@($audioTracks | Where-Object { $_.Lang -in @('chi','zho','yue','cmn','jpn','kor','tha','vie','hin') }).Count -gt 0)

        $baseNoExtPre = [System.IO.Path]::GetFileNameWithoutExtension($outPath)
        $jsonPre = Join-Path $Mp4Root "${baseNoExtPre}.json"
        if (Test-Path $jsonPre) {
            try {
                $metaPre = Get-Content -Path $jsonPre -Raw -Encoding UTF8 | ConvertFrom-Json
                if ($metaPre.keep_all_audio -eq $true) {
                    $hasForeignOrig = $true
                } elseif (-not $metaPre.PSObject.Properties['keep_all_audio'] -and $metaPre.genres -and ($metaPre.genres -contains 'Martial Arts')) {
                    $hasForeignOrig = $true
                }
            } catch {}
        }

        $engMain = $nonComm | Where-Object { $_.Lang -eq 'eng' } | Select-Object -First 1
        if ($hasForeignOrig -and $nonComm.Count -gt 0) {
            $idxList = ($nonComm | ForEach-Object { "$($_.Index)" }) -join ","
            $audioArgs = @("-a", $idxList)
            $audioNote = "Foreign/martial arts: keeping $($nonComm.Count) non-commentary track(s) ($idxList)"
        } elseif ($engMain) {
            $audioArgs = @("-a", "$($engMain.Index)")
            $audioNote = "English track $($engMain.Index) only (no dup/commentary)"
        } else {
            $audioArgs = @("--all-audio")
            $audioNote = "Fallback: keeping all ($($audioTracks.Count)) audio tracks"
        }

        $start = Get-Date
        Write-Host "`n[$($start.ToString('HH:mm:ss'))] Encoding $($mkv.FullName) -> $outPath" -ForegroundColor Cyan
        Write-Host "  Audio policy: $audioNote" -ForegroundColor DarkCyan

        $hbArgs = @(
            "-i", $mkv.FullName,
            "-o", $outPath,
            "--preset", "Fast 480p30",
            "-q", "23",
            "--markers"
        ) + $audioArgs + @(
            "--aencoder", "av_aac",
            "--ab", "128",
            "--all-subtitles",
            "--subtitle-burned=none",
            "--subtitle-default=none",
            "--optimize"
        )
        $lastEncWrite = [datetime]::MinValue
        $encSlug = [System.IO.Path]::GetFileNameWithoutExtension($outPath)
        & $hb @hbArgs 2>&1 | ForEach-Object {
            $ln = "$_"
            if ($ln -match 'Encoding:\s*task\s+\d+\s+of\s+\d+,\s*(\d+(?:\.\d+)?)\s*%(?:\s*\(([^)]+)\))?') {
                $pct = [double]$Matches[1]
                $meta = if ($Matches[2]) { $Matches[2].Trim() } else { "" }
                $fps = ""
                $eta = ""
                if ($meta -match '(\d+(?:\.\d+)?\s*fps)') { $fps = $Matches[1] }
                if ($meta -match 'ETA\s+([0-9hms]+)') { $eta = $Matches[1] }
                $now = Get-Date
                if (($now - $lastEncWrite).TotalSeconds -ge 1.5 -or $pct -ge 99.5) {
                    $lastEncWrite = $now
                    $payload = @{
                        slug = $encSlug
                        pct = [math]::Min(100, [math]::Round($pct, 1))
                        fps = $fps
                        eta = $eta
                        updated = $now.ToString("o")
                    } | ConvertTo-Json -Compress
                    Write-JsonAtomic -Path $LiveEncJson -Content $payload
                }
            } elseif ($ln -notmatch '^\s*$') {
                Write-Host $ln
            }
        }
        $exitCode = $LASTEXITCODE
        Remove-Item -Path $LiveEncJson -Force -ErrorAction SilentlyContinue
        $mins = [math]::Round(((Get-Date) - $start).TotalMinutes, 1)
        if ($exitCode -eq 0 -and (Test-Path $outPath)) {
            $mb = [math]::Round(((Get-Item $outPath).Length / 1MB), 1)
            $status = "OK"
            $encoded++
            Write-Host "DONE: $outName ($mb MB in $mins min)" -ForegroundColor Green

            $ts = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
            "$ts,`"$($mkv.FullName)`",`"$outPath`",$status,$mb,$mins" | Add-Content -Path $LogFile -Encoding UTF8

            $baseNoExt = [System.IO.Path]::GetFileNameWithoutExtension($outPath)
            $jsonSidecar = Join-Path $Mp4Root "${baseNoExt}.json"
            $posterSidecar = Join-Path $Mp4Root "${baseNoExt}-poster.jpg"
            $tagScript = Join-Path $ScriptDir "tag-mp4.py"
            $agentScript = Join-Path $ScriptDir "dvd-agent.py"
            $py = (Get-Command python -ErrorAction SilentlyContinue).Source
            if ($py -and (Test-Path $agentScript) -and -not (Test-Path $jsonSidecar)) {
                & $py $agentScript fetch $baseNoExt
            }
            if ((Test-Path $jsonSidecar) -and (Test-Path $tagScript) -and $py) {
                $tagArgs = @($tagScript, $outPath, $jsonSidecar)
                if (Test-Path $posterSidecar) { $tagArgs += $posterSidecar }
                & $py @tagArgs
            }

            $recScript = Join-Path $ScriptDir "record-stored.py"
            if ($py -and (Test-Path $recScript)) { & $py $recScript $outPath $hb }

            $catScript = Join-Path $ScriptDir "build-catalog.py"
            $logScript = Join-Path $ScriptDir "update-log.py"
            if ($py -and (Test-Path $catScript)) { & $py $catScript | Out-Null }
            if ($py -and (Test-Path $logScript)) { & $py $logScript --event "ENCODE OK : $outName ($mb MB in $mins min, RF 23 / AAC 128k | $audioNote)" | Out-Null }
            if ($py -and (Test-Path $agentScript)) {
                & $py $agentScript supervise $baseNoExt --phase encode --status OK --detail "$mb MB in $mins min | $audioNote" | Out-Null
            }
        } else {
            $ts = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
            "$ts,`"$($mkv.FullName)`",`"$outPath`",FAILED (exit $exitCode),0,$mins" | Add-Content -Path $LogFile -Encoding UTF8
            Write-Host "FAILED: $outName (exit $exitCode)" -ForegroundColor Red
            Remove-Item -Path $outPath -Force -ErrorAction SilentlyContinue
            $logScript = Join-Path $ScriptDir "update-log.py"
            $py = (Get-Command python -ErrorAction SilentlyContinue).Source
            if ($py -and (Test-Path $logScript)) { & $py $logScript --event "ENCODE FAILED : $outName (exit $exitCode)" | Out-Null }
        }
    }
    return $encoded
}

if ($Watch) {
    Write-Host "=== Encode Watcher Ready (polling every ${PollSeconds}s) ===" -ForegroundColor Cyan
    while ($true) {
        $null = Invoke-EncodePass
        Start-Sleep -Seconds $PollSeconds
    }
} else {
    $null = Invoke-EncodePass
}
