param(
    [string]$OutDir = ".",
    [int]$MaxDepth = 4,
    [int]$MinLargeMB = 100,
    [switch]$IncludeRemovable
)

# ⚠️ 已弃用（2026-08）：深度截断 + 慢。请改用：
#   python scan.py --all --out-dir <目录>

$ErrorActionPreference = "SilentlyContinue"
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$scanScript = Join-Path $scriptDir "scan_disk.ps1"
$recommendScript = Join-Path $scriptDir "inject_recommendations.py"

if (-not (Test-Path -LiteralPath $scanScript)) {
    throw "scan_disk.ps1 not found next to scan_all_drives.ps1"
}

# 优先使用 pwsh (PS7+) 以启用并行扫描
$pwshExe = (Get-Command pwsh -ErrorAction SilentlyContinue)
$psExe = if ($pwshExe) { $pwshExe.Source } else { "powershell" }
if ($pwshExe) { Write-Host "Using PowerShell 7 (pwsh) for parallel scanning" }
else { Write-Host "Using Windows PowerShell 5.1 (sequential mode)" }

New-Item -ItemType Directory -Path $OutDir -Force | Out-Null

$driveTypes = @("Fixed")
if ($IncludeRemovable) { $driveTypes += "Removable" }

$volumes = Get-Volume | Where-Object {
    $_.DriveLetter -and $_.DriveType -in $driveTypes -and $_.FileSystemType
} | Sort-Object DriveLetter

$startTime = Get-Date
$scans = @()

foreach ($v in $volumes) {
    $letter = [string]$v.DriveLetter
    $driveOut = Join-Path $OutDir ($letter + "_drive")
    New-Item -ItemType Directory -Path $driveOut -Force | Out-Null
    Write-Host ("Scanning drive " + $letter + ": -> " + $driveOut)
    & $psExe -ExecutionPolicy Bypass -File $scanScript -Drive $letter -OutDir $driveOut -MaxDepth $MaxDepth -MinLargeMB $MinLargeMB
    $jsonPath = Join-Path $driveOut "scan_data.json"
    if (Test-Path -LiteralPath $jsonPath) {
        if (Test-Path -LiteralPath $recommendScript) {
            & python $recommendScript $jsonPath | Out-Null
        }
        $data = Get-Content -LiteralPath $jsonPath -Raw -Encoding UTF8 | ConvertFrom-Json
        # scan_json 使用相对于 all_drives_scan.json 所在目录的路径
        $relJsonPath = ($letter + "_drive\scan_data.json")
        $scans += [PSCustomObject]@{
            drive = $letter
            label = $v.FileSystemLabel
            file_system = $v.FileSystemType
            scan_json = $relJsonPath
            total_gb = $data.drive_info.total_gb
            used_gb = $data.drive_info.used_gb
            free_gb = $data.drive_info.free_gb
            pct_used = $data.drive_info.pct_used
            status = if ($data.drive_info.free_gb -lt 15 -or $data.drive_info.pct_used -gt 90) { "critical" } elseif ($data.drive_info.pct_used -gt 80) { "tight" } else { "ok" }
            top_categories = @($data.categories | Sort-Object size_gb -Descending | Select-Object -First 5)
            top_large_files = @($data.large_files | Sort-Object size_gb -Descending | Select-Object -First 10)
        }
    }
}

$summary = [PSCustomObject]@{
    meta = [PSCustomObject]@{
        scan_time = $startTime.ToString("yyyy-MM-dd HH:mm:ss")
        duration_sec = [math]::Round(((Get-Date) - $startTime).TotalSeconds, 1)
        max_depth = $MaxDepth
        min_large_mb = $MinLargeMB
        include_removable = [bool]$IncludeRemovable
    }
    drives = @($scans)
    pressure = [PSCustomObject]@{
        tight_drives = @($scans | Where-Object { $_.status -ne "ok" } | Select-Object -ExpandProperty drive)
        roomy_drives = @($scans | Where-Object { $_.free_gb -gt 50 -and $_.pct_used -lt 80 } | Select-Object -ExpandProperty drive)
    }
}

$outPath = Join-Path $OutDir "all_drives_scan.json"
$summary | ConvertTo-Json -Depth 50 | Set-Content -LiteralPath $outPath -Encoding UTF8
Write-Host ("All-drive scan complete: " + $outPath)

# ─── 扫描结果摘要（必须让用户知道扫到了什么）──────────────────
Write-Host ""
Write-Host ("=" * 60)
Write-Host "扫描结果摘要"
Write-Host ("=" * 60)

foreach ($s in $scans) {
    $letter = $s.drive
    $total = $s.total_gb
    $used = $s.used_gb
    $free = $s.free_gb
    $pct = $s.pct_used
    $status = $s.status
    $label = $s.label

    $statusIcon = switch ($status) {
        "critical" { "[!]" }
        "tight"    { "[~]" }
        default    { "[OK]" }
    }

    $barFilled = [int]($pct / 10)
    $bar = ("#" * $barFilled) + ("." * (10 - $barFilled))

    Write-Host ""
    Write-Host ("  $statusIcon ${letter}: $label")
    Write-Host ("     [$bar] $([math]::Round($pct))% 已用")
    Write-Host ("     总量 $([math]::Round($total,1)) GB | 已用 $([math]::Round($used,1)) GB | 可用 $([math]::Round($free,1)) GB")

    if ($status -eq "critical") {
        Write-Host "     >>> 空间严重不足！建议立即清理或迁移 <<<"
    } elseif ($status -eq "tight") {
        Write-Host "     >>> 空间偏紧，建议关注 <<<"
    }
}

# 紧张盘和宽裕盘
$tightDrives = @($scans | Where-Object { $_.status -ne "ok" } | Select-Object -ExpandProperty drive)
$roomyDrives = @($scans | Where-Object { $_.free_gb -gt 50 -and $_.pct_used -lt 80 } | Select-Object -ExpandProperty drive)

if ($tightDrives.Count -gt 0 -and $roomyDrives.Count -gt 0) {
    Write-Host ""
    Write-Host ("  空间紧张: " + (($tightDrives | ForEach-Object { "${_}:" }) -join ", "))
    Write-Host ("  空间宽裕: " + (($roomyDrives | ForEach-Object { "${_}:" }) -join ", "))
    Write-Host "  >>> 可考虑将数据从紧张盘迁移到宽裕盘 <<<"
}

# 各盘 Top 3 大文件
Write-Host ""
Write-Host "  各盘大文件 Top 3:"
foreach ($s in $scans) {
    $letter = $s.drive
    $files = $s.top_large_files | Select-Object -First 3
    foreach ($f in $files) {
        $short = if ($f.path -match "\\") { $f.path.Split("\")[-1] } else { $f.path }
        Write-Host ("    ${letter}: $short ($([math]::Round($f.size_gb,1)) GB) [$($f.category)]")
    }
}

Write-Host ""
Write-Host ("=" * 60)
Write-Host "下一步建议:"
Write-Host "  python scripts\plan_cleanup.py $outPath --output $($OutDir)\cleanup_plan.json"
Write-Host "  python scripts\build_multi_report.py $outPath --output $($OutDir)\multi_report.html"
Write-Host ("=" * 60)
