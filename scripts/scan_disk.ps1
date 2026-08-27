param([string]$Drive="C",[string]$OutDir=".",[int]$MinLargeMB=100, [int]$MaxDepth=4)

# ⚠️ 已弃用（2026-08）：本脚本 MaxDepth=4 截断导致大面积漏计（曾把 96 GB 用户
# 数据误报为"不可访问系统区域"），且 PS5.1 顺序模式极慢（6 分钟以上）。
# 请改用：python scan.py --drive C --out-dir <目录>  （全深度、完整对账、约 20-60 秒）

# ─── 初始化 ──────────────────────────────────────────────────
$ErrorActionPreference = "SilentlyContinue"
$startTime = Get-Date
$driveLetter = $Drive.ToUpper()
$script:errorCount = 0

# 驱动器信息
$di = Get-PSDrive -Name $driveLetter -ErrorAction Stop
$totalGB = [math]::Round(($di.Used + $di.Free) / 1GB, 2)
$usedGB  = [math]::Round($di.Used / 1GB, 2)
$freeGB  = [math]::Round($di.Free / 1GB, 2)
$pctUsed = [math]::Round($usedGB / $totalGB * 100, 1)
Write-Host ("Scan " + $driveLetter + ": " + $totalGB + " GB total, " + $usedGB + " GB used (" + $pctUsed + "%)")

# ─── .NET 兼容性检测 ─────────────────────────────────────────
# EnumerationOptions 只在 .NET Core 2.1+ (PS7) 可用
# PS 5.1 用 .NET Framework，需要用 GetFileSystemEntries(path, pattern) 替代
$script:useEnumOpts = $false
try {
    $null = [System.IO.EnumerationOptions]
    $script:useEnumOpts = $true
} catch {
    $script:useEnumOpts = $false
}

function Get-DirEntries {
    param([string]$Path)
    # 返回当前目录下的子目录和文件路径
    if ($script:useEnumOpts) {
        $eo = [System.IO.EnumerationOptions]::new()
        $eo.RecurseSubdirectories = $false
        $eo.IgnoreInaccessible = $true
        return [System.IO.Directory]::EnumerateFileSystemEntries($Path, "*", $eo)
    } else {
        # PS 5.1 兼容：GetFileSystemEntries 不支持 EnumerationOptions
        # 但会抛异常处理不可访问目录
        return [System.IO.Directory]::GetFileSystemEntries($Path, "*")
    }
}

# ─── 递归扫描函数 ────────────────────────────────────────────
function Scan-Dir {
    param([string]$Path, [int]$MinMB, [int]$Depth=0, [int]$MaxDepth=3)
    $result = [PSCustomObject]@{
        path=$Path; size_gb=0.0; pct=0.0; file_count=0
        _bytes=[int64]0; children=@(); large_files=@()
    }
    if ($Depth -gt $MaxDepth) { return $result }

    $totalSize = [int64]0; $fileCount = 0; $largeFiles = @(); $childDirs = @()

    try {
        $entries = Get-DirEntries -Path $Path
        foreach ($entry in $entries) {
            $isDir = [System.IO.Directory]::Exists($entry)
            if ($isDir) {
                $childDirs += $entry
            } else {
                $fi = [System.IO.FileInfo]::new($entry)
                $totalSize += $fi.Length
                $fileCount++
                if ($fi.Length -ge ($MinMB * 1MB)) {
                    $n = $fi.Name.ToLower(); $cat = "other"
                    if ($n -in @("pagefile.sys","hiberfil.sys","swapfile.sys")) { $cat = "system" }
                    elseif ($n -like "*.vhdx" -or $n -like "*.vhd") { $cat = "wsl" }
                    $largeFiles += [PSCustomObject]@{
                        path=$fi.FullName; size_gb=[math]::Round($fi.Length/1GB,2)
                        size_mb=[math]::Round($fi.Length/1MB,1); category=$cat
                    }
                }
            }
        }
    } catch {
        $script:errorCount++
    }

    foreach ($child in $childDirs) {
        $sub = Scan-Dir -Path $child -MinMB $MinMB -Depth ($Depth+1) -MaxDepth $MaxDepth
        if ($sub.size_gb -gt 0) { $totalSize += $sub._bytes; $fileCount += $sub.file_count }
        if ($sub.children.Count -gt 0 -or $sub.size_gb -gt 0.01) { $result.children += $sub }
        if ($sub.large_files.Count -gt 0) { $largeFiles += $sub.large_files }
    }

    $result._bytes = $totalSize
    $result.size_gb = [math]::Round($totalSize / 1GB, 2)
    $result.file_count = $fileCount
    $result.large_files = @($largeFiles | Sort-Object size_mb -Descending | Select-Object -First 20)
    return $result
}

# ─── 百分比计算 ──────────────────────────────────────────────
function Set-Pct {
    param($Node, [int64]$Total)
    if ($Total -gt 0 -and $Node._bytes -gt 0) {
        $Node.pct = [math]::Round($Node._bytes / $Total * 100, 1)
    }
    foreach ($c in $Node.children) { Set-Pct -Node $c -Total $Total }
}

# ─── 扁平化树 ────────────────────────────────────────────────
function Flatten-Tree {
    param($Nodes, [int]$Depth=0, [string]$Parent="")
    $result = @()
    foreach ($n in $Nodes) {
        $path = $n.path
        $result += [PSCustomObject]@{
            path=$path; size_gb=$n.size_gb; depth=$Depth; parent=$Parent; pct=$n.pct
        }
        $kids = $n.children
        if ($kids -and $kids.Count -gt 0) {
            $result += Flatten-Tree -Nodes $kids -Depth ($Depth+1) -Parent $path
        }
    }
    return $result
}

# ─── 扫描顶级目录 ────────────────────────────────────────────
$exclude = @('$Recycle.Bin','System Volume Information','Recovery','Windows.old')
$topDirs = Get-ChildItem ($driveLetter + ":\") -Directory -Force -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -notin $exclude }

$treeResults = @(); $allLargeFiles = @(); $totalSizeBytes = [int64]0; $totalFiles = 0; $idx = 0

# PS7+ 并行扫描；PS5 回退到顺序扫描
$useParallel = $PSVersionTable.PSVersion.Major -ge 7 -and $topDirs.Count -gt 1

if ($useParallel) {
    Write-Host "  (PowerShell 7 parallel mode)"
    $results = $topDirs | ForEach-Object -Parallel {
        $script:errCount = 0
        $script:useEO = $false
        try { $null = [System.IO.EnumerationOptions]; $script:useEO = $true } catch {}

        function Get-DirEntriesInner {
            param([string]$P)
            if ($script:useEO) {
                $eo = [System.IO.EnumerationOptions]::new()
                $eo.RecurseSubdirectories = $false
                $eo.IgnoreInaccessible = $true
                return [System.IO.Directory]::EnumerateFileSystemEntries($P, "*", $eo)
            } else {
                return [System.IO.Directory]::GetFileSystemEntries($P, "*")
            }
        }

        function Scan-DirInner {
            param([string]$P, [int]$MinMB, [int]$D=0, [int]$MD=3)
            $r = [PSCustomObject]@{
                path=$P; size_gb=0.0; pct=0.0; file_count=0
                _bytes=[int64]0; children=@(); large_files=@()
            }
            if ($D -gt $MD) { return $r }
            $ts=[int64]0; $fc=0; $lf=@(); $cd=@()
            try {
                $es = Get-DirEntriesInner -P $P
                foreach ($e in $es) {
                    if ([System.IO.Directory]::Exists($e)) { $cd += $e }
                    else {
                        $fi = [System.IO.FileInfo]::new($e)
                        $ts += $fi.Length; $fc++
                        if ($fi.Length -ge ($MinMB * 1MB)) {
                            $nn = $fi.Name.ToLower(); $ct = "other"
                            if ($nn -in @("pagefile.sys","hiberfil.sys","swapfile.sys")) { $ct = "system" }
                            elseif ($nn -like "*.vhdx" -or $nn -like "*.vhd") { $ct = "wsl" }
                            $lf += [PSCustomObject]@{path=$fi.FullName; size_gb=[math]::Round($fi.Length/1GB,2); size_mb=[math]::Round($fi.Length/1MB,1); category=$ct}
                        }
                    }
                }
            } catch { $script:errCount++ }
            foreach ($c in $cd) {
                $s = Scan-DirInner -P $c -MinMB $MinMB -D ($D+1) -MD $MD
                if ($s.size_gb -gt 0) { $ts += $s._bytes; $fc += $s.file_count }
                if ($s.children.Count -gt 0 -or $s.size_gb -gt 0.01) { $r.children += $s }
                if ($s.large_files.Count -gt 0) { $lf += $s.large_files }
            }
            $r._bytes = $ts
            $r.size_gb = [math]::Round($ts / 1GB, 2)
            $r.file_count = $fc
            $r.large_files = @($lf | Sort-Object size_mb -Descending | Select-Object -First 20)
            return $r
        }
        $r = Scan-DirInner -P $_.FullName -MinMB $using:MinLargeMB -MD $using:MaxDepth
        $r | Add-Member -NotePropertyName "_errors" -NotePropertyValue $script:errCount
        $r
    } -ThrottleLimit 4

    $idx = 0
    foreach ($r in $results) {
        $idx++
        Write-Host ("  [" + $idx + "/" + $topDirs.Count + "] " + (Split-Path $r.path -Leaf) + "...")
        if ($r.size_gb -gt 0.01) {
            $treeResults += $r; $totalSizeBytes += $r._bytes; $totalFiles += $r.file_count
        }
        if ($r.large_files.Count -gt 0) { $allLargeFiles += $r.large_files }
        if ($r._errors) { $script:errorCount += $r._errors }
    }
} else {
    Write-Host "  (PowerShell 5 sequential mode)"
    foreach ($dir in $topDirs) {
        $idx++
        Write-Host ("  [" + $idx + "/" + $topDirs.Count + "] " + $dir.Name + "...")
        $r = Scan-Dir -Path $dir.FullName -MinMB $MinLargeMB -MaxDepth $MaxDepth
        if ($r.size_gb -gt 0.01) {
            $treeResults += $r; $totalSizeBytes += $r._bytes; $totalFiles += $r.file_count
        }
        if ($r.large_files.Count -gt 0) { $allLargeFiles += $r.large_files }
    }
}

foreach ($r in $treeResults) { Set-Pct -Node $r -Total $totalSizeBytes }

# ─── 深度扫描已知大文件位置 ───────────────────────────────────
$userDirs = Get-ChildItem ($driveLetter + ":\Users") -Directory -ErrorAction SilentlyContinue
foreach ($u in $userDirs) {
    $wslDir = Join-Path $u.FullName "AppData\Local\wsl"
    if (Test-Path $wslDir) {
        Write-Host ("  deep: " + $wslDir + "...")
        $r = Scan-Dir -Path $wslDir -MinMB $MinLargeMB -MaxDepth 6
        if ($r.large_files.Count -gt 0) { $allLargeFiles += $r.large_files }
    }
}

# ─── 根目录大文件 ────────────────────────────────────────────
$rootFiles = Get-ChildItem ($driveLetter + ":\") -Force -ErrorAction SilentlyContinue |
    Where-Object { -not $_.PSIsContainer -and $_.Length -ge ($MinLargeMB * 1MB) }
foreach ($f in $rootFiles) {
    $n = $f.Name.ToLower(); $cat = "other"
    if ($n -in @("pagefile.sys","hiberfil.sys","swapfile.sys")) { $cat = "system" }
    $allLargeFiles += [PSCustomObject]@{
        path=$f.FullName; size_gb=[math]::Round($f.Length/1GB,2)
        size_mb=[math]::Round($f.Length/1MB,1); category=$cat
    }
}

# ─── 分类 ────────────────────────────────────────────────────
$known = @{Users="User Data"; Windows="Windows System"; "Program Files"="Applications"; "Program Files (x86)"="Applications"; ProgramData="System Data"}
$catMap = @{}; $otherSize = 0.0
foreach ($r in $treeResults) {
    $dn = Split-Path $r.path -Leaf
    if ($known.ContainsKey($dn)) {
        $c = $known[$dn]
        if (-not $catMap.ContainsKey($c)) { $catMap[$c] = 0.0 }
        $catMap[$c] += $r.size_gb
    } else { $otherSize += $r.size_gb }
}
$sysHidden = ($allLargeFiles | Where-Object { $_.category -eq "system" } | Measure-Object -Property size_gb -Sum).Sum
if ($sysHidden -gt 0) { $catMap["System Hidden"] = $sysHidden }
$wslTotal = ($allLargeFiles | Where-Object { $_.category -eq "wsl" } | Measure-Object -Property size_gb -Sum).Sum
if ($wslTotal -gt 0) { $catMap["WSL"] = [math]::Round($wslTotal, 1) }
if ($otherSize -gt 0) { $catMap["Other"] = [math]::Round($otherSize, 2) }

$categories = @()
$catMap.GetEnumerator() | Sort-Object Value -Descending | ForEach-Object {
    $categories += [PSCustomObject]@{
        name=$_.Key; display=$_.Key
        size_gb=[math]::Round($_.Value,1); pct=0.0
    }
}

# 添加不可访问的系统空间
$scannedTotal = ($catMap.Values | Measure-Object -Sum).Sum
$uncounted = [math]::Round($usedGB - $scannedTotal, 1)
if ($uncounted -gt 1.0) {
    $categories += [PSCustomObject]@{
        name="Inaccessible System"; display="Inaccessible System"
        size_gb=$uncounted; pct=0.0
    }
}
foreach ($c in $categories) { $c.pct = [math]::Round($c.size_gb / $usedGB * 100, 1) }

# ─── 定向缓存深扫（MaxDepth 4 看不到的深层缓存）─────────────
# inject_recommendations.py 依赖 tree 中的路径匹配来检测缓存
# 但浏览器缓存在 depth 7+，用户 Temp 在 depth 5，超出 MaxDepth 4
# 这里对已知缓存位置做定向深扫，结果作为独立树节点加入 tree
# 注意：必须在分类计算之后执行，避免重复计入分类
$cachePatterns = @(
    "AppData\Local\Temp",
    "AppData\Local\Google\Chrome\User Data",
    "AppData\Local\Microsoft\Edge\User Data",
    "AppData\Local\BraveSoftware\Brave-Browser\User Data",
    "AppData\Local\pip\Cache",
    "AppData\Local\npm-cache",
    "AppData\Roaming\npm-cache",
    "AppData\Local\uv\cache",
    "AppData\Local\Yarn\Cache",
    "AppData\Local\pnpm\cache",
    "AppData\Local\pnpm-store",
    "AppData\Local\.pnpm-store",
    "AppData\Local\go-build",
    "AppData\Local\cargo",
    "AppData\Local\CrashDumps",
    "AppData\Local\Microsoft\Windows\INetCache",
    "Windows\SoftwareDistribution\Download",
    "Windows\Temp"
)
$cacheNodes = @()
foreach ($u in $userDirs) {
    foreach ($pattern in $cachePatterns) {
        $cachePath = Join-Path $u.FullName $pattern
        if (Test-Path $cachePath) {
            $r = Scan-Dir -Path $cachePath -MinMB $MinLargeMB -MaxDepth 8
            if ($r.size_gb -gt 0.01) {
                $cacheNodes += $r
            }
        }
    }
}
# 也扫描系统级缓存
$sysCachePatterns = @(
    "Windows\SoftwareDistribution\Download",
    "Windows\Temp"
)
foreach ($pattern in $sysCachePatterns) {
    $sysPath = Join-Path ($driveLetter + ":\") $pattern
    if (Test-Path $sysPath) {
        $r = Scan-Dir -Path $sysPath -MinMB $MinLargeMB -MaxDepth 4
        if ($r.size_gb -gt 0.01) {
            $cacheNodes += $r
        }
    }
}
# 回收站（主扫描排除了 $Recycle.Bin，这里单独扫）
$recyclePath = Join-Path ($driveLetter + ":\") '$Recycle.Bin'
if (Test-Path $recyclePath) {
    $r = Scan-Dir -Path $recyclePath -MinMB $MinLargeMB -MaxDepth 3
    if ($r.size_gb -gt 0.01) {
        $cacheNodes += $r
    }
}
# 缓存节点加入 treeResults（分类已在上面完成，不会重复计入）
# 先收集主扫描树中已有的路径，避免重复添加
$existingPaths = @{}
function Collect-Paths($Nodes) {
    foreach ($n in $Nodes) {
        $existingPaths[$n.path.ToLower()] = $n
        if ($n.children) { Collect-Paths $n.children }
    }
}
Collect-Paths $treeResults
$addedCount = 0; $replacedCount = 0
foreach ($cn in $cacheNodes) {
    $key = $cn.path.ToLower()
    if ($existingPaths.ContainsKey($key)) {
        # 路径已存在：用更深的缓存扫描结果替换浅层节点
        $existing = $existingPaths[$key]
        $existing.size_gb = $cn.size_gb
        $existing._bytes = $cn._bytes
        $existing.file_count = $cn.file_count
        $existing.children = $cn.children
        $existing.large_files = $cn.large_files
        $replacedCount++
    } else {
        $treeResults += $cn
        $existingPaths[$key] = $cn
        $addedCount++
    }
}
if ($cacheNodes.Count -gt 0) {
    Write-Host ("  cache scan: " + $cacheNodes.Count + " locations (" + $addedCount + " new, " + $replacedCount + " deepened)")
}

# ─── 扁平化 ──────────────────────────────────────────────────
$flattened = Flatten-Tree -Nodes $treeResults

# ─── 输出 ────────────────────────────────────────────────────
$endTime = Get-Date; $dur = [math]::Round(($endTime - $startTime).TotalSeconds, 1)

function Count-Dirs($Nodes) {
    foreach ($n in $Nodes) { $script:dirCount++; if ($n.children) { Count-Dirs $n.children } }
}
$dirCount = 0; if ($treeResults) { Count-Dirs $treeResults }

$output = @{
    meta = @{
        drive=$driveLetter
        scan_time=$startTime.ToString("yyyy-MM-dd HH:mm:ss")
        duration_sec=$dur
        total_dirs=$dirCount
        total_files=$totalFiles
        min_large_mb=$MinLargeMB
        ps_version=$PSVersionTable.PSVersion.ToString()
        error_count=$script:errorCount
    }
    drive_info=@{total_gb=$totalGB; used_gb=$usedGB; free_gb=$freeGB; pct_used=$pctUsed}
    tree=@($treeResults | Sort-Object size_gb -Descending)
    flattened=@($flattened)
    large_files=@($allLargeFiles | Sort-Object size_mb -Descending | Select-Object -First 50)
    categories=@($categories)
    recommendations=@{safe=@(); recommended=@(); deep=@()}
}

$outPath = Join-Path $OutDir "scan_data.json"
$json = $output | ConvertTo-Json -Depth 50
# 用 UTF8 编码写入，确保中文正确
$utf8NoBom = [System.Text.UTF8Encoding]::new($false)
[System.IO.File]::WriteAllText($outPath, $json, $utf8NoBom)
Write-Host ("Done! " + $dur + "s, output: " + $outPath)
if ($script:errorCount -gt 0) {
    Write-Host ("  " + $script:errorCount + " access errors (inaccessible directories skipped)")
}
