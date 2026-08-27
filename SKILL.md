---
name: Disk Space Analyzer
description: >
  Windows disk space manager for analyzing, cleaning, migrating, archiving, and
  optimizing storage across all drives, not just C:. Use this skill whenever the
  user mentions low disk space, C drive full, Windows cleanup, storage
  optimization, moving data to another drive, deleting caches, migrating files,
  archiving old projects, consolidating duplicates, WSL/Docker/WeChat/Steam/
  browser/dev cache bloat, or asks why their computer storage is full. This
  skill should guide the user through diagnosis, human-readable decisions, safe
  cleanup, file migration, archive/consolidation, execution logging, and
  post-action verification.
---

# Disk Space Analyzer

This skill turns Windows disk management into an expert workflow. The user
should make decisions like "I still use Docker" or "WeChat files can move to
D:"; the agent should handle scanning, classification, safe command selection,
cleanup execution, file migration, archive operations, logging, and
verification.

## 核心承诺：完整对账

扫描器的第一职责是回答"已用容量到底由什么构成"。每一份扫描结果都必须满足：

- **各项分类之和 + 无法访问目录 + NTFS 开销 = 实际已用容量**（误差 < 0.5 GB）
- 全深度扫描，不限制层数（历史教训：旧的 MaxDepth=4 截断曾把 96 GB 用户数据
  误报为"不可访问系统区域"，导致用户误判）
- 无法访问的目录逐个列出并计数，绝不并入一个模糊的大桶

呈现结论时，先给用户这张对账表（summarize.py 会自动生成），再谈清理建议。

## Working Directory

All script paths in this document are relative to the skill root directory.
The skill path contains spaces (`Disk Space Analyzer`), so **always quote
absolute paths** in shell commands:

```bash
cd "C:\Users\dsk\.agents\skills\Disk Space Analyzer"
python "C:\Users\dsk\.agents\skills\Disk Space Analyzer\scripts\scan.py" --drive C --out-dir "C:\Users\xxx\C盘分析"
```

## 核心原则

Do not treat disk management as "delete large files." Treat it as:

1. Diagnose storage pressure across all drives (完整对账).
2. Explain why space is full in plain language.
3. Ask user-level decision questions.
4. Produce safe, recommended, archive, and deep plans.
5. Execute confirmed cleanups (delete caches/temp).
6. Execute confirmed migrations (move data to other drives).
7. Execute confirmed archives (compress and relocate old data).
8. Re-scan and report actual results.

## Terminology

This skill uses four consistent bucket names throughout all data files and
scripts:

| Bucket | Meaning | Auto-executable |
|---|---|---|
| `safe` | Cache, temp files, rebuildable data | Yes, after user confirms "保守清理" |
| `recommended` | Needs user judgment (still using? can migrate?) | No, per-item confirmation |
| `archive` | Archive/consolidation (old projects, duplicates, large files) | No, per-item confirmation |
| `deep` | System-level changes, admin required | No, explicit per-item confirmation |

## 编码与调用约定（重要）

- 所有 Python 脚本已内置 `sys.stdout.reconfigure(encoding="utf-8")`，
  直接运行即可，**无需** `chcp 65001`，PowerShell/Git Bash 管道下中文均正常。
- 直接用 `python scripts/xxx.py` 调用（路径含空格要加引号）；
  **不要**用 `Start-Process` 包一层。
- 长任务（扫描）每 2 秒输出一行进度 `[进度] 12s · 45,678 目录 · ...`，
  结束时打印 `=== SCAN COMPLETE ===` / `=== CLEANUP COMPLETE ===` 标记行，
  便于轮询判断是否卡住。
- 日志一律带时间戳写入输出目录：`cleanup_<时间戳>.json`（真实执行）、
  `cleanup_dryrun_<时间戳>.json`（预览，绝不覆盖真实记录）、
  `cleanup_log_latest.json`（最新一次真实执行的稳定指针）。
  脚本结束时都会打印日志的绝对路径。

## When To Use Which Workflow

### 用户问磁盘清理 / C 盘满了 / 空间优化

标准三步（全盘诊断，推荐）：

```bash
# 1. 扫描全部固定硬盘（约每盘 0.5~1 分钟，全深度）
python scripts/scan.py --all --out-dir "<output-dir>"

# 2. 注入建议 + 生成决策计划（对每份 <盘>_drive/scan_data.json 自动处理）
python scripts/inject_recommendations.py "<output-dir>\C_drive\scan_data.json"
python scripts/plan_cleanup.py "<output-dir>\all_drives_scan.json" --output "<output-dir>\cleanup_plan.json"

# 3. 一键人类可读结论（直接转述给用户）
python scripts/summarize.py "<output-dir>\C_drive\scan_data.json"
```

然后读 `cleanup_plan.json`，总结原因、问决策问题、给出四桶方案。

### 用户只要求扫一个盘

```bash
python scripts/scan.py --drive C --out-dir "<output-dir>"
python scripts/inject_recommendations.py "<output-dir>\scan_data.json"
python scripts/plan_cleanup.py "<output-dir>\scan_data.json" --output "<output-dir>\cleanup_plan.json"
python scripts/summarize.py "<output-dir>\scan_data.json"
python scripts/build_report.py "<output-dir>\scan_data.json" --output "<output-dir>\report.html"
```

### 用户要更准的系统区数字

非管理员扫描会有约 2~6 GB 无法访问目录（系统还原点、部分受保护目录）。
如需细分，用**管理员权限**重跑 `scan.py`（会自动调 `vssadmin` 测量卷影副本，
并可进入 System Volume Information）：

```bash
# 管理员终端中
python scripts/scan.py --drive C --out-dir "<output-dir>"
```

### 用户只要报告、不清理

只跑扫描 + build_report.py。生成的 report.html 已内联 Chart.js，
**双击即可用浏览器打开**，包含：对账瀑布表（各项之和=已用）、
分类环形图、任意深度下钻树、Top 目录/文件表、四桶建议。

### 用户要安全清理

1. 生成管理计划（同上）。
2. 先 dry-run 预览（会列出每个路径 [OK]/[SKIP+原因]，白名单外的路径
   提前可见，不会静默跳过）：

```bash
python scripts/execute_cleanup.py "<output-dir>\cleanup_plan.json" --bucket safe --dry-run
```

3. 用户确认"保守清理"后执行：

```bash
python scripts/execute_cleanup.py "<output-dir>\cleanup_plan.json" --bucket safe
```

执行输出会诚实对比"预计 X GB → 实际释放 Y GB"，被占用跳过的文件会
计数并提示"关闭浏览器后重跑可释放更多"。

Never include system behavior changes, data deletion, app migrations,
or virtual disk deletion in safe cleanup.

### 用户要迁移文件到其他盘

1. 生成管理计划。
2. Present the `recommended` bucket migration actions to the user.
3. After confirmation, execute using `execute_migration.py`:

```bash
# Dry run first
python scripts/execute_migration.py "<output-dir>\cleanup_plan.json" --bucket recommended --target-drive D --dry-run

# Execute migration
python scripts/execute_migration.py "<output-dir>\cleanup_plan.json" --bucket recommended --target-drive D

# With symlink (keeps original path working)
python scripts/execute_migration.py "<output-dir>\cleanup_plan.json" --bucket recommended --target-drive D --symlink
```

For app-specific migrations (WeChat, QQ, Steam, Epic), `execute_migration.py`
prints step-by-step application-level guides instead of moving files directly.

### 用户要归档旧项目 / 大文件

1. 生成管理计划。
2. Present the `archive` bucket actions to the user.
3. After confirmation:

```bash
python scripts/execute_migration.py "<output-dir>\cleanup_plan.json" --bucket archive --target-drive D --mode archive
```

### Interactive Web UI (with deletion buttons)

```bash
python scripts/server.py --plan "<output-dir>\cleanup_plan.json" --scan "<output-dir>\scan_data.json"
```

The server prints a URL (`http://127.0.0.1:PORT/`) to open in the browser.

**Three-tier allowlist:**
| Button | Can act on |
|--------|-----------|
| 🗑️ Permanently delete (rm) | `safe` (green) tier only |
| ♻️ Move to Recycle Bin (trash) | `safe` + `recommended` (green + yellow) |
| 🔗 Show in Explorer (open) | all tiers |

## 用户通知协议

### MUST inform user (automatic, no blocking)

| Event | How | Script |
|-------|-----|--------|
| Scan complete | `=== SCAN COMPLETE ===` 摘要行 + summarize.py 完整对账表 | `scan.py` |
| Plan generated | Show four-bucket summary with estimated GB per bucket | Agent presents `cleanup_plan.json` |
| Cleanup executed | 每项"预计 vs 实际释放"、跳过数、日志绝对路径 | `execute_cleanup.py` |
| Migration executed | per-action result, moved GB, space change on both drives | `execute_migration.py` |
| Any error or skip | [SKIP]/[FAIL]/[WARN] with reason | Both executors |

### MUST get user confirmation (blocking)

| Action | What user sees | How confirmed |
|--------|---------------|---------------|
| Delete (safe bucket) | Full action list with paths, estimated GB, rollback notes | `SessionLogger.confirm_actions()` — user types `yes` |
| Migrate files | Source path, target path, mode (move/archive), estimated size | `SessionLogger.confirm_actions()` |
| Archive + delete original | Compression ratio estimate, original will be deleted | `SessionLogger.confirm_actions()` |
| Deep system changes | Full explanation of system impact | Agent asks in natural language |

The `--yes` / `-y` flag bypasses interactive confirmation for automation
scenarios. The agent should NEVER use `--yes` without explaining to the user
what will happen.

The user can also type `dry` at the confirmation prompt to switch to dry-run
mode (preview without executing).

### CAN run in background (no confirmation needed)

| Action | Why it's safe | Still logged? |
|--------|--------------|---------------|
| Scanning drives | Read-only, no modifications | Yes — `session_log.json` |
| Generating plan | No execution, just analysis | Yes |
| Dry-run preview | No actual changes | Yes (独立 dryrun 日志) |
| Building reports | Read-only | Yes |

### Session logging

All operations are tracked in `session_log.json` in the output directory.
The agent should read it at the end of a workflow to present a comprehensive
session summary.

## Safety Rules

Read `references/windows-space-rules.md` before deep cleanup, migration, or
developer-environment cleanup.

Hard safety boundaries:

- Do not delete user documents, photos, source code, project folders, or chat
  records automatically.
- Do not delete `.vhdx` / `.vhd` virtual disks directly.
- Do not delete browser Cookies, Local Storage, Login Data, extension data, or
  password stores.
- Do not manually delete files inside `WinSxS`, `System32`, or `DriverStore`.
- Do not unregister WSL distributions, prune Docker volumes, delete models, or
  uninstall apps without explicit per-item confirmation.
- Do not modify pagefile, hibernation, system restore, or CompactOS without
  explaining the effect and getting explicit confirmation.
- Do not migrate system directories, Program Files, or virtual disks.
- Do not migrate files while the related application is running.

## Scripts

### `scripts/scan.py` （主扫描器）

全深度、完整对账的多线程扫描器。**取代 scan_disk.ps1 / scan_all_drives.ps1**
（旧 PS 扫描器已弃用：MaxDepth=4 截断导致大面积漏计、PS5.1 顺序模式极慢）。

- `os.scandir` + 线程池：整盘百万级文件约 20~60 秒
- 无深度限制，跳过 junction/符号链接防止重复计数
- 分类体系互斥完备：每字节恰好归一类，对账残差单列
- 无权限目录逐个记录（`denied_dirs`），管理员权限下自动测量卷影副本
- 进度每 2 秒一行；`meta` 记录 admin/error_count/denied_count
- 树按 10MB 阈值剪枝（`--min-node-mb` 可调），但节点大小是全深度子树总量

```bash
python scripts/scan.py --drive C --out-dir "<dir>"          # 单盘
python scripts/scan.py --all --out-dir "<dir>"              # 全部固定盘
# 选项: --min-large-mb 100  --min-node-mb 10  --max-workers 8
```

### `scripts/summarize.py` （一键人类可读结论）

从 scan_data.json 直接打印：盘概况、**完整对账表（各项之和=实际已用）**、
"其中"交叉透视（WSL/node_modules/聊天文件/模型等）、Top 目录/文件、
四桶建议汇总。Agent 直接把输出转述给用户即可，不需要手写解析脚本。

### `scripts/inject_recommendations.py`

Analyzes `scan_data.json` and injects data-driven management recommendations
into four buckets. Path-pattern based; no hardcoded estimates.

### `scripts/plan_cleanup.py`

Builds a decision-oriented plan from `all_drives_scan.json` or
`scan_data.json`. Read-only.

### `scripts/execute_cleanup.py`

Safely executes confirmed cleanup actions.

- **执行前预览**：每个路径 [OK]/[SKIP+原因] 提前列出，无静默跳过
- **诚实汇报**：预计 vs 实际释放；被占用文件计数 + "关闭应用后重跑"提示
- **日志带时间戳**：`cleanup_<ts>.json` / `cleanup_dryrun_<ts>.json` 分离，
  真实记录永不被 dry-run 覆盖；另写 `cleanup_log_latest.json` 稳定指针
- 浏览器进程检测：清理浏览器缓存前提示关闭
- Path whitelist + forbidden patterns; records free space before/after

### `scripts/execute_migration.py`

Safely executes confirmed migration and archive actions. Source whitelist
(Users\, ProgramData\), forbidden patterns, target space pre-check, process
detection, app-specific guides (WeChat/QQ/Steam/Epic), symlink support,
archive mode, structured `migration_log.json`.

### `scripts/build_report.py`

Generates the single-drive HTML report. Chart.js 与 treemap 插件直接内联，
静态 report.html 双击可开；首页是"已用容量完整构成 · 对账"瀑布表。

### `scripts/build_multi_report.py`

Multi-drive comparison report from `all_drives_scan.json`.

### `scripts/server.py`

Interactive web server (report + deletion panel). Reuses
`build_report.py:build_report_data()`.

## Output Contract

### `scan_data.json`

```json
{
  "meta": {
    "drive": "C", "scan_time": "2026-08-27 20:06:10",
    "duration_sec": 22.5, "total_dirs": 166362, "total_files": 1138725,
    "scanner": "python-scandir-v2", "admin": false,
    "error_count": 0, "denied_count": 138
  },
  "drive_info": {"total_gb": 199.17, "used_gb": 153.44, "free_gb": 45.73,
                  "pct_used": 77.0, "used_bytes": 164803581952},
  "reconciliation": {
    "used_bytes": 164803581952, "scanned_bytes": 158785000000,
    "unaccounted_gb": 5.59, "unaccounted_pct": 3.6,
    "denied_count": 138, "sum_check": "ok",
    "rows": [{"label": "用户 AppData\\Local", "size_gb": 51.7, "pct": 33.7,
               "kind": "category", "note": "..."},
              {"label": "无法访问目录 + NTFS 开销", "size_gb": 5.6,
               "kind": "residual", "note": "..."}]
  },
  "categories": [{"name": "user_local", "display": "用户 AppData\\Local",
                   "size_gb": 51.7, "pct": 33.7, "note": "..."}],
  "tree": [{"path": "C:\\Users", "size_gb": 97.67, "pct": 63.7,
             "file_count": 900000, "children": []}],
  "flattened": [], "largest_dirs": [], "large_files": [],
  "notable": [{"name": "WSL 虚拟磁盘目录", "size_gb": 13.3, "count": 5}],
  "denied_dirs": ["C:\\System Volume Information"],
  "recommendations": {"safe": [], "recommended": [], "archive": [], "deep": []}
}
```

### `all_drives_scan.json`

```json
{
  "meta": {"scan_time": "...", "duration_sec": 120.0, "scanner": "python-scandir-v2"},
  "drives": [
    {"drive": "C", "scan_json": "C_drive/scan_data.json",
     "free_gb": 45.7, "used_gb": 153.4, "pct_used": 77.0, "status": "ok"}
  ],
  "pressure": {"tight_drives": [], "roomy_drives": ["D"]}
}
```

### `cleanup_plan.json` / `cleanup_<ts>.json` / `migration_log.json`

与旧版结构一致；cleanup 日志新增字段：`estimated_gb`（预计）、`freed_gb`
（实际）、`locked_skipped`（被占用跳过数）。dry-run 日志文件名前缀为
`cleanup_dryrun_`。

## Human-Readable Response Pattern

When presenting results, prefer:

1. "为什么满了"（先给完整对账表：各项之和 = 实际已用）
2. "现在能安全释放多少"（保守清理）
3. "如果愿意迁移/归档，还能释放多少"（迁移+归档）
4. "我需要你决定的几件事"
5. "确认后我会执行并复查"

Avoid leading with raw tables unless the user asks for details.
对账表里超过 5% 的"无法访问+NTFS"残差要主动说明，并建议管理员复扫。
