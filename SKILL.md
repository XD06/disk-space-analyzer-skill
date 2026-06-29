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

## Working Directory

All script paths in this document are relative to the skill root directory.
Before running any command, `cd` to the skill root:

```powershell
cd "C:\Users\dsk\.agents\skills\Disk Space Analyzer"
```

Alternatively, use absolute paths for every script invocation.

## Core Principle

Do not treat disk management as "delete large files." Treat it as:

1. Diagnose storage pressure across all drives.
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

## When To Use Which Workflow

### User asks for disk cleanup / C drive full / space optimization

Use the V2 full workflow:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\scan_all_drives.ps1 -OutDir <output-dir> -MaxDepth 4
python scripts\plan_cleanup.py <output-dir>\all_drives_scan.json --output <output-dir>\cleanup_plan.json
python scripts\build_multi_report.py <output-dir>\all_drives_scan.json --output <output-dir>\multi_report.html
```

Then read `cleanup_plan.json`, summarize the cause, ask the generated decision
questions, and present the four management buckets.

### User explicitly asks to scan one drive

Use the single-drive workflow:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\scan_disk.ps1 -Drive C -OutDir <output-dir> -MaxDepth 4
python scripts\inject_recommendations.py <output-dir>\scan_data.json
python scripts\build_report.py <output-dir>\scan_data.json --output <output-dir>\report.html
```

### User wants only a report

Scan and generate the HTML report. Do not clean anything.

### User wants safe cleanup

1. Generate the management plan.
2. Present the `safe` bucket to the user.
3. After confirmation, execute using `execute_cleanup.py`:

```bash
python scripts\execute_cleanup.py <output-dir>\cleanup_plan.json --bucket safe
```

Never include system behavior changes, data deletion, app migrations,
or virtual disk deletion in safe cleanup.

### User wants to migrate files to another drive

1. Generate the management plan.
2. Present the `recommended` bucket migration actions to the user.
3. After confirmation, execute using `execute_migration.py`:

```bash
# Dry run first
python scripts\execute_migration.py <output-dir>\cleanup_plan.json --bucket recommended --target-drive D --dry-run

# Execute migration
python scripts\execute_migration.py <output-dir>\cleanup_plan.json --bucket recommended --target-drive D

# With symlink (keeps original path working)
python scripts\execute_migration.py <output-dir>\cleanup_plan.json --bucket recommended --target-drive D --symlink
```

For app-specific migrations (WeChat, QQ, Steam, Epic), `execute_migration.py`
prints step-by-step application-level guides instead of moving files directly.

### User wants to archive old projects / large files

1. Generate the management plan.
2. Present the `archive` bucket actions to the user.
3. After confirmation, execute using `execute_migration.py` with archive mode:

```bash
# Archive (compress + move, delete original)
python scripts\execute_migration.py <output-dir>\cleanup_plan.json --bucket archive --target-drive D --mode archive

# Archive but keep original (for safety)
python scripts\execute_migration.py <output-dir>\cleanup_plan.json --bucket archive --target-drive D --mode archive --symlink
```

## V2 Workflow

### Step 1: Full-drive inventory

Prefer scanning all fixed drives because Windows space problems are often
multi-drive imbalance problems: C: is full while D:/E: have room for migration.

Use:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\scan_all_drives.ps1 -OutDir <output-dir> -MaxDepth 4 -MinLargeMB 100
```

If PowerShell 7 (`pwsh`) is installed, the scanner automatically uses it for
parallel scanning (4-way parallel on top-level directories). On Windows
PowerShell 5.1, it falls back to sequential mode.

Outputs:

- `<drive>_drive\scan_data.json` for each scanned drive
- `all_drives_scan.json` with pressure summary and per-drive references

Use `-IncludeRemovable` only if the user asks to include USB/removable drives.

### Step 2: Classify and plan

Run:

```bash
python scripts\plan_cleanup.py <output-dir>\all_drives_scan.json --output <output-dir>\cleanup_plan.json
```

The plan contains:

- `summary`: tight drives, roomy drives, estimated recoverable space per bucket
- `questions`: user-level questions to ask
- `buckets.safe`: conservative cleanup actions
- `buckets.recommended`: migration/optimization actions needing confirmation
- `buckets.archive`: archive/consolidation actions needing confirmation
- `buckets.deep`: system-level or invasive actions

### Step 3: Explain the cause

Give a short natural-language diagnosis:

- Which drive is under pressure
- Which drive can receive migrated data
- Top causes: system files, user downloads, chat files, WSL/Docker, games,
  models, browser/app caches, Windows updates, old project artifacts,
  duplicate dependencies

Avoid dumping raw paths first. Start with "why this happened."

### Step 4: Ask decision questions

Read `references/decision-interview.md` when cleanup decisions are needed.
Ask only questions the user can answer:

- Do you still use WSL/Docker/this game/this software?
- Can downloads/chat files/models move to D:/E:?
- Are old projects still needed? Can they be archived?
- Is it OK to close WeChat/browser/Docker while cleaning/migrating?
- Do you accept a reboot?
- Do you want only no-risk cleanup?

Do not ask users whether to run raw commands unless they are technical and ask
for command-level control.

### Step 5: Present four buckets

Use these terms:

1. **保守清理** — does not affect normal function. (safe)
2. **迁移优化** — usually safe, but requires user confirmation or app closure.
   Moves data to other drives or optimizes virtual disks. (recommended)
3. **归档重整** — compress and relocate old data, or consolidate duplicates.
   (archive)
4. **深度整理** — changes system behavior, app layout, rollback ability, or
   requires administrator privileges. (deep)

Each action should include:

- estimated GB
- why it exists
- risk
- whether it needs admin rights
- whether an app must be closed
- rollback or recovery note

## User Notification Protocol

Not all operations carry the same risk. The agent must follow this protocol
to decide what to communicate and when:

### MUST inform user (automatic, no blocking)

These happen automatically but the user MUST be told the results:

| Event | How | Script |
|-------|-----|--------|
| Scan complete | Print drive-by-drive summary (status, usage bar, top files) | `scan_all_drives.ps1` |
| Plan generated | Show four-bucket summary with estimated GB per bucket | Agent presents `cleanup_plan.json` |
| Cleanup executed | Print per-action result (freed GB, items removed, space before/after) | `execute_cleanup.py` via `SessionLogger` |
| Migration executed | Print per-action result (moved GB, source→target, space change on both drives) | `execute_migration.py` via `SessionLogger` |
| App-guided migration | Print step-by-step application instructions (WeChat, QQ, Steam, etc.) | `execute_migration.py` |
| Any error or skip | Print [SKIP]/[FAIL] with reason | Both executors |

### MUST get user confirmation (blocking)

These MUST NOT proceed without explicit user confirmation:

| Action | What user sees | How confirmed |
|--------|---------------|---------------|
| Delete (safe bucket) | Full action list with paths, estimated GB, rollback notes | `SessionLogger.confirm_actions()` — user types `yes` |
| Migrate files | Source path, target path, mode (move/archive), estimated size | `SessionLogger.confirm_actions()` — user types `yes` |
| Archive + delete original | Compression ratio estimate, original will be deleted | `SessionLogger.confirm_actions()` — user types `yes` |
| Deep system changes | Full explanation of system impact | Agent asks in natural language |

The `--yes` / `-y` flag bypasses interactive confirmation for automation
scenarios. The agent should NEVER use `--yes` without explaining to the user
what will happen.

The user can also type `dry` at the confirmation prompt to switch to dry-run
mode (preview without executing).

### CAN run in background (no confirmation needed)

These are safe enough to run without per-item confirmation, but results MUST
still be logged and summarized:

| Action | Why it's safe | Still logged? |
|--------|--------------|---------------|
| Scanning drives | Read-only, no modifications | Yes — `session_log.json` |
| Generating plan | No execution, just analysis | Yes |
| Dry-run preview | No actual changes | Yes |
| Building reports | Read-only | Yes |

### Session logging

All operations across the entire workflow are tracked in a single
`session_log.json` file. This file accumulates entries across multiple
script invocations:

```
session_log.json
├── scan: scan_complete (drive count, per-drive summary)
├── user_confirm: confirmed/cancelled (what user approved)
├── cleanup: cleanup_start → cleanup_complete (actions, freed GB)
├── migration: migration_start → migration_complete (actions, moved GB)
└── notify: info/warn/error messages
```

The agent should read `session_log.json` at the end of a workflow to present
a comprehensive session summary to the user.

### Step 6: Execute only confirmed actions

**Cleanup execution** — use `execute_cleanup.py` to execute confirmed safe
actions. This script enforces:

- **Path whitelist validation** — only deletes from known safe roots (Temp,
  browser cache dirs, package manager caches, Recycle Bin)
- **Before/after space recording** — logs free space before and after each action
- **Structured logging** — writes `cleanup_log.json` with per-action results
- **Forbidden path protection** — refuses to touch user data, system files,
  virtual disks, browser login data

```bash
# Dry run first — show what would be deleted
python scripts\execute_cleanup.py <output-dir>\cleanup_plan.json --bucket safe --dry-run

# Execute safe actions
python scripts\execute_cleanup.py <output-dir>\cleanup_plan.json --bucket safe

# Execute specific actions by ID
python scripts\execute_cleanup.py <output-dir>\cleanup_plan.json --action-ids "C-safe-temp-files,C-safe-recycle-bin"
```

**Migration execution** — use `execute_migration.py` to execute confirmed
migration actions. This script enforces:

- **Source path whitelist** — only migrates user data (Users\, ProgramData\)
- **Forbidden migration patterns** — refuses to touch system dirs, Program
  Files, virtual disks, system files
- **Target space pre-check** — verifies target drive has enough free space
- **Process detection** — checks if relevant apps are running before migrating
- **App-specific guides** — for WeChat/QQ/Steam/Epic, prints step-by-step
  application-level migration instructions instead of moving files
- **Symlink support** — `--symlink` creates a link at original path for app
  compatibility (requires admin or developer mode)
- **Archive mode** — `--mode archive` compresses with zipfile before moving
- **Structured logging** — writes `migration_log.json`

```bash
# Dry run — show what would be migrated
python scripts\execute_migration.py <output-dir>\cleanup_plan.json --bucket recommended --target-drive D --dry-run

# Execute migrations
python scripts\execute_migration.py <output-dir>\cleanup_plan.json --bucket recommended --target-drive D

# Execute archive operations
python scripts\execute_migration.py <output-dir>\cleanup_plan.json --bucket archive --target-drive D --mode archive

# Manual single migration
python scripts\execute_migration.py --source "C:\Users\x\Downloads" --target-drive D
```

For `deep` actions, both executors only print guidance — they do not
auto-execute them. The agent should present the guidance to the user and help
them perform the action manually.

After execution:

- re-run scan for affected drive(s) if meaningful
- rebuild report so it shows before/after results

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

### `scripts/scan_disk.ps1`

Single-drive scanner. Uses .NET `System.IO.Directory` API for speed.
Automatically detects PowerShell version: on PS 7+ uses `EnumerationOptions` +
parallel scanning (4-way); on PS 5.1 falls back to `GetFileSystemEntries` +
sequential mode. Also performs targeted deep scans of known cache locations
(browser caches, package manager caches, Temp, Recycle Bin) that are beyond
`MaxDepth 4`, so `inject_recommendations.py` can detect them.

Produces `scan_data.json` with `tree`, `flattened`, `large_files`, `categories`,
and `recommendations`.

Useful options:

```powershell
-Drive C
-OutDir <output-dir>
-MaxDepth 3   # faster overview
-MaxDepth 4   # deeper default
-MinLargeMB 100
```

The `meta` section includes `ps_version` and `error_count` so the agent can
report if some directories were inaccessible.

### `scripts/scan_all_drives.ps1`

All fixed-drive scanner. Calls `scan_disk.ps1` once per drive and produces
`all_drives_scan.json`. Automatically prefers `pwsh` (PS7) when available.

### `scripts/inject_recommendations.py`

Analyzes `scan_data.json` and injects data-driven management recommendations.
Does not hardcode any app names or fixed estimates — all recommendations are
derived from actual scan data (path patterns, file sizes, category matching).

Generates four categories of recommendations:

- **safe**: temp files, browser cache, package manager cache, recycle bin
- **recommended**: migration (chat files, game libraries, models, downloads),
  optimization (WSL compact, Docker prune, duplicate Chromium)
- **archive**: old project artifacts (node_modules, target, dist), large
  installers/ISOs, duplicate node_modules, multi-version SDKs
- **deep**: hibernation, pagefile, Windows update cache

Includes automatic deduplication: same-path nodes are merged (keeping the
deeper one), and parent-child nesting is resolved.

### `scripts/plan_cleanup.py`

Builds a decision-oriented plan from either `all_drives_scan.json` or
`scan_data.json`. It does not delete or move anything. Resolves relative
`scan_json` paths with multi-strategy fallback for robustness.

### `scripts/execute_cleanup.py`

Safely executes confirmed cleanup actions from `cleanup_plan.json`.

- Validates all paths against a whitelist before deleting
- Records free space before and after each action
- Writes structured `cleanup_log.json`
- Only auto-executes `safe` bucket; other buckets only print guidance
- Supports `--dry-run` to preview without deleting
- Uses ASCII-only output for Windows console compatibility

### `scripts/execute_migration.py`

Safely executes confirmed migration and archive actions from
`cleanup_plan.json`. Complements `execute_cleanup.py` — cleanup deletes
rebuildable data, migration relocates useful-but-large data.

- **Source path whitelist**: only migrates from `Users\` and `ProgramData\`
- **Forbidden patterns**: refuses system dirs, Program Files, .vhdx, etc.
- **Target space pre-check**: verifies target drive has enough space
- **Process detection**: checks if related apps are running
- **App-specific guides**: WeChat/QQ/Steam/Epic get step-by-step instructions
- **Two modes**: `move` (direct move) and `archive` (compress + move)
- **Symlink support**: `--symlink` creates link at original path
- **Structured logging**: writes `migration_log.json`
- Supports `--dry-run` to preview without moving
- Can be used with `--source` for manual single-path migration

```bash
# From plan
python scripts\execute_migration.py cleanup_plan.json --bucket recommended --target-drive D
python scripts\execute_migration.py cleanup_plan.json --bucket archive --target-drive D --mode archive

# Manual
python scripts\execute_migration.py --source "C:\Users\x\Downloads" --target-drive D
python scripts\execute_migration.py --source "C:\Users\x\old_project" --target-drive D --mode archive
```

### `scripts/build_report.py`

Generates the single-drive HTML report.

### `scripts/build_multi_report.py`

Generates a multi-drive comparison HTML report from `all_drives_scan.json`.
Shows all drives side by side with pressure analysis, per-drive categories,
four-bucket recommendation summary, and a **migration decision matrix** that
classifies each migration candidate as:
- Direct move (user data)
- Archive move (installers, ISOs)
- App-guided migration (WeChat, QQ, Steam, Epic)

## Output Contract

### `scan_data.json`

```json
{
  "meta": {
    "drive": "C",
    "scan_time": "2026-06-29 20:34:55",
    "duration_sec": 57.2,
    "total_dirs": 8432,
    "total_files": 124581,
    "min_large_mb": 100,
    "ps_version": "7.4.0",
    "error_count": 12
  },
  "drive_info": {"total_gb": 199.17, "used_gb": 135.45, "free_gb": 63.72, "pct_used": 68.0},
  "tree": [],
  "flattened": [],
  "large_files": [],
  "categories": [],
  "recommendations": {"safe": [], "recommended": [], "archive": [], "deep": []}
}
```

### `all_drives_scan.json`

```json
{
  "meta": {"scan_time": "2026-06-29 21:30:00", "duration_sec": 120.0},
  "drives": [
    {"drive": "C", "scan_json": "C_drive/scan_data.json", "free_gb": 12.4, "status": "critical"}
  ],
  "pressure": {"tight_drives": ["C"], "roomy_drives": ["D"]}
}
```

### `cleanup_plan.json`

```json
{
  "summary": {
    "drive_count": 2,
    "tight_drives": ["C"],
    "roomy_drives": ["D"],
    "estimated_safe_gb": 5.2,
    "estimated_recommended_gb": 40.0,
    "estimated_archive_gb": 15.0,
    "estimated_deep_gb": 12.0
  },
  "questions": [],
  "actions": [],
  "buckets": {
    "safe": [],
    "recommended": [],
    "archive": [],
    "deep": []
  }
}
```

### `cleanup_log.json`

Written by `execute_cleanup.py` after execution:

```json
{
  "cleanup_time": "2026-06-29 20:41:42",
  "total_freed_gb": 0.26,
  "action_count": 2,
  "dry_run": false,
  "results": [
    {
      "name": "清理临时文件 (Temp)",
      "action_id": "C-safe-temp-files",
      "bucket": "safe",
      "status": "executed",
      "freed_gb": 0.26,
      "removed_items": 1719,
      "skipped_items": 40,
      "free_before_gb": 63.62,
      "free_after_gb": 63.88,
      "errors": []
    }
  ]
}
```

### `migration_log.json`

Written by `execute_migration.py` after execution:

```json
{
  "migration_time": "2026-06-29 22:00:00",
  "target_drive": "D",
  "mode": "move",
  "total_moved_gb": 25.5,
  "manual_guide_count": 2,
  "action_count": 3,
  "dry_run": false,
  "results": [
    {
      "name": "迁移聊天文件",
      "status": "manual_guide",
      "app_name": "微信",
      "guide": "1. 打开微信 -> 设置 -> 文件管理 -> 更改\n2. ..."
    },
    {
      "name": "整理下载/桌面大文件",
      "status": "migrated",
      "source": "C:\\Users\\xxx\\Downloads",
      "target": "D:\\Migrated\\xxx\\Downloads",
      "moved_size_gb": 12.3,
      "source_free_before_gb": 12.4,
      "source_free_after_gb": 24.7,
      "target_free_before_gb": 500.0,
      "target_free_after_gb": 487.7,
      "symlink_created": false
    }
  ]
}
```

## Human-Readable Response Pattern

When presenting results, prefer:

1. "为什么满了"
2. "现在能安全释放多少"（保守清理）
3. "如果愿意迁移/归档，还能释放多少"（迁移+归档）
4. "我需要你决定的几件事"
5. "确认后我会执行并复查"

Avoid leading with raw tables unless the user asks for details.
