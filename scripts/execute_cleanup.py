"""execute_cleanup.py — 安全执行确认的清理操作

从 cleanup_plan.json 中按 action ID 执行确认的操作。
只执行 safe 桶的操作；recommended/archive/deep 桶只打印操作指引，不自动执行。

安全机制：
  - 路径白名单校验：只允许删除已知安全根路径下的文件
  - 执行前预览：先列出每个路径 [OK]/[SKIP+原因]，跳过项不再静默
  - 前后空间记录：每个操作前后记录磁盘可用空间
  - 诚实汇报：打印"预计 X GB → 实际 Y GB"，被占用跳过的文件计数并给出关闭应用提示
  - 日志带时间戳：cleanup_<时间戳>.json；dry-run 写独立文件，绝不覆盖真实执行记录
  - 交互确认：删除前必须向用户展示操作清单并确认（--yes 跳过）

用法:
  python execute_cleanup.py cleanup_plan.json --bucket safe --dry-run
  python execute_cleanup.py cleanup_plan.json --bucket safe
  python execute_cleanup.py cleanup_plan.json --action-ids c-safe-xxx --yes
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

# ── 编码：强制 UTF-8，修复 PowerShell/管道中文乱码 ────────────
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

sys.path.insert(0, str(Path(__file__).parent))
from session_log import SessionLogger

# ─── 安全白名单 ──────────────────────────────────────────────

SAFE_PATH_PREFIXES = [
    os.environ.get("TEMP", ""),
    os.path.join(os.environ.get("LOCALAPPDATA", ""), "Temp"),
    r"C:\Windows\Temp",
]

BROWSER_CACHE_NAMES = {"cache", "code cache", "gpucache", "shadercache",
                       "shader cache", "cachestorage", "cache_data"}

FORBIDDEN_PATTERNS = [
    "\\cookies", "\\local storage", "\\login data", "\\extensions",
    "\\winsxs\\", "\\system32\\", "\\driverstore\\",
    ".vhdx", ".vhd",
    "\\desktop\\", "\\documents\\", "\\pictures\\", "\\source\\",
]

# 浏览器进程名 → 缓存清理前应关闭的应用（只提示，不阻断）
BROWSER_PROCESSES = {
    "chrome.exe": "Chrome", "msedge.exe": "Edge", "brave.exe": "Brave",
    "firefox.exe": "Firefox", "vivaldi.exe": "Vivaldi",
}


def load_json(path: str) -> dict:
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def get_free_space_gb(drive_letter: str) -> float:
    try:
        import ctypes
        free_bytes = ctypes.c_ulonglong(0)
        ctypes.windll.kernel32.GetDiskFreeSpaceExW(
            ctypes.c_wchar_p(f"{drive_letter}:\\"), None, None,
            ctypes.byref(free_bytes)
        )
        return round(free_bytes.value / (1024 ** 3), 2)
    except Exception:
        return 0.0


def is_path_safe(path: str) -> tuple[bool, str]:
    """检查路径是否在安全白名单内。返回 (是否安全, 原因)。"""
    lower = path.lower()

    for pattern in FORBIDDEN_PATTERNS:
        if pattern in lower:
            return False, f"命中禁止模式 {pattern}"

    for prefix in SAFE_PATH_PREFIXES:
        if prefix and lower.startswith(prefix.lower()):
            return True, "安全路径前缀内"

    parts = lower.replace("/", "\\").split("\\")
    if any(name in BROWSER_CACHE_NAMES for name in parts):
        browser_keywords = ["chrome", "edge", "chromium", "firefox", "brave", "vivaldi"]
        if any(kw in lower for kw in browser_keywords):
            return True, "浏览器缓存目录"

    cache_keywords = ["npm-cache", "pip\\cache", "pip-cache", "uv\\cache", "uv-cache",
                      "yarn\\cache", "yarn-cache", "pnpm\\cache", "pnpm-store",
                      "pnpm-cache", "go-build", "cargo\\registry\\cache"]
    if any(kw in lower for kw in cache_keywords):
        return True, "包管理器缓存"

    if "$recycle.bin" in lower:
        return True, "回收站"

    return False, "不在安全白名单内（如确需清理请人工确认后手动处理）"


def is_process_running(process_names: list[str]) -> list[str]:
    running = []
    try:
        # tasklist 输出编码随控制台代码页变化（GBK/UTF-8），用 replace 容错；
        # 进程名是 ASCII，坏字节不影响匹配
        result = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, errors="replace", timeout=10
        )
        for line in result.stdout.lower():
            for name in process_names:
                if name in line and name not in running:
                    running.append(name)
    except Exception:
        pass
    return running


def detect_browser_warnings(paths: list[str]) -> list[str]:
    """路径涉及浏览器缓存时，检测正在运行的浏览器并返回提示。"""
    lower_all = " ".join(paths).lower()
    if not any(b in lower_all for b in ("chrome", "edge", "chromium", "brave", "vivaldi")):
        return []
    running = is_process_running(list(BROWSER_PROCESSES))
    if not running:
        return []
    apps = sorted({BROWSER_PROCESSES[p] for p in running if p in BROWSER_PROCESSES})
    return [f"检测到 {'/'.join(apps)} 正在运行：被占用的缓存文件会跳过，"
            f"关闭后重跑可释放剩余部分"]


# ─── 执行器 ──────────────────────────────────────────────────

def _remove_path(item_path: str, result: dict) -> None:
    """删除单个文件/目录，统计被占用跳过的项。"""
    try:
        if os.path.isdir(item_path):
            def _on_error(func, p, exc_info):
                result["skipped_items"] += 1
                result["locked_skipped"] += 1
                result["errors"].append(f"无法删除 {p}: {exc_info[1]}")
            shutil.rmtree(item_path, onerror=_on_error)
            result["removed_items"] += 1
        else:
            os.remove(item_path)
            result["removed_items"] += 1
    except PermissionError as e:
        result["skipped_items"] += 1
        result["locked_skipped"] += 1
        result["errors"].append(f"文件被占用，跳过 {item_path}: {e}")
    except FileNotFoundError:
        pass
    except Exception as e:
        result["skipped_items"] += 1
        result["errors"].append(f"无法删除 {item_path}: {e}")


def execute_safe_action(action: dict, drive: str, dry_run: bool = False) -> dict:
    """执行一个 safe 桶操作。返回执行结果（含预计 vs 实际对比）。"""
    paths = action.get("paths", [])
    title = action.get("title", action.get("name", "unknown"))
    result = {
        "name": title,
        "action_id": action.get("id", ""),
        "paths": paths,
        "estimated_gb": action.get("estimated_gb", action.get("size_gb", 0)),
        "freed_gb": 0.0,
        "removed_items": 0,
        "skipped_items": 0,
        "locked_skipped": 0,
        "errors": [],
    }

    if dry_run:
        result["status"] = "dry_run"
        return result

    # 只执行白名单内的路径；跳过的路径已在执行前预览中列明
    safe_paths, skipped = [], []
    for p in paths:
        ok, reason = is_path_safe(p)
        (safe_paths if ok else skipped).append((p, reason))
    if skipped:
        result["skipped_items"] += len(skipped)
        result["errors"].append(
            f"跳过 {len(skipped)} 个白名单外路径: "
            + "; ".join(p for p, _ in skipped))
    if not safe_paths:
        result["errors"].append("没有可执行的安全路径")
        return result

    free_before = get_free_space_gb(drive)
    result["free_before_gb"] = free_before

    for p, _ in safe_paths:
        try:
            if not os.path.exists(p):
                result["skipped_items"] += 1
                continue
            if os.path.isdir(p):
                for item in os.listdir(p):
                    _remove_path(os.path.join(p, item), result)
            else:
                _remove_path(p, result)
        except Exception as e:
            result["skipped_items"] += 1
            result["errors"].append(f"无法处理 {p}: {e}")

    free_after = get_free_space_gb(drive)
    result["free_after_gb"] = free_after
    result["freed_gb"] = round(max(0, free_after - free_before), 2)
    return result


def execute_special_action(action: dict, drive: str, dry_run: bool = False) -> dict:
    """执行特殊 safe 操作（回收站、npm cache 等命令式清理）。"""
    title = action.get("title", action.get("name", "unknown"))
    cmd = action.get("cmd", "") or action.get("action", "")
    result = {
        "name": title,
        "action_id": action.get("id", ""),
        "paths": action.get("paths", []),
        "estimated_gb": action.get("estimated_gb", action.get("size_gb", 0)),
        "freed_gb": 0.0, "removed_items": 0, "skipped_items": 0,
        "locked_skipped": 0, "errors": [],
    }

    if dry_run:
        print(f"    [OK]  命令: {cmd}", flush=True)
        result["status"] = "dry_run"
        return result

    free_before = get_free_space_gb(drive)
    if "clear-recyclebin" in cmd.lower() or "回收站" in title:
        try:
            subprocess.run(["powershell", "-Command", "Clear-RecycleBin -Force"],
                         capture_output=True, timeout=60)
            result["removed_items"] = 1
        except Exception as e:
            result["errors"].append(f"清空回收站失败: {e}")
    elif "npm cache clean" in cmd:
        try:
            subprocess.run(["npm", "cache", "clean", "--force"],
                         capture_output=True, timeout=120)
            result["removed_items"] = 1
        except Exception as e:
            result["errors"].append(f"npm cache clean 失败: {e}")
    elif "pip cache purge" in cmd:
        try:
            subprocess.run(["pip", "cache", "purge"],
                         capture_output=True, timeout=120)
            result["removed_items"] = 1
        except Exception as e:
            result["errors"].append(f"pip cache purge 失败: {e}")
    elif "uv cache clean" in cmd:
        try:
            subprocess.run(["uv", "cache", "clean"],
                         capture_output=True, timeout=120)
            result["removed_items"] = 1
        except Exception as e:
            result["errors"].append(f"uv cache clean 失败: {e}")
    else:
        return execute_safe_action(action, drive, dry_run)

    free_after = get_free_space_gb(drive)
    result["free_before_gb"] = free_before
    result["free_after_gb"] = free_after
    result["freed_gb"] = round(max(0, free_after - free_before), 2)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="安全执行确认的清理操作")
    parser.add_argument("plan_json", help="cleanup_plan.json 路径")
    parser.add_argument("--action-ids", default="", help="要执行的 action ID 列表，逗号分隔")
    parser.add_argument("--bucket", choices=["safe", "recommended", "archive", "deep"],
                        help="执行整个桶（仅 safe 会真正删除）")
    parser.add_argument("--dry-run", action="store_true",
                        help="只打印将要执行的操作，不实际删除")
    parser.add_argument("--yes", "-y", action="store_true",
                        help="跳过交互确认（用于自动化场景，谨慎使用）")
    parser.add_argument("--log-dir", default=None,
                        help="日志输出目录（默认与 plan_json 同目录）")
    args = parser.parse_args()

    plan = load_json(args.plan_json)
    plan_path = Path(args.plan_json)
    log_dir = Path(args.log_dir) if args.log_dir else plan_path.parent
    log_dir.mkdir(parents=True, exist_ok=True)

    session = SessionLogger(log_dir)

    # 收集要执行的 actions
    actions_to_run = []
    if args.action_ids:
        id_set = {aid.strip() for aid in args.action_ids.split(",") if aid.strip()}
        all_actions = list(plan.get("actions", []) or [])
        for bucket_actions in (plan.get("buckets", {}) or {}).values():
            all_actions.extend(bucket_actions)
        for action in all_actions:
            if action.get("id") in id_set:
                actions_to_run.append(action)
    if args.bucket:
        actions_to_run.extend((plan.get("buckets", {}) or {}).get(args.bucket, []))

    if not actions_to_run:
        print("没有找到匹配的操作。请用 --action-ids 或 --bucket 指定。")
        sys.exit(1)

    seen_ids = set()
    unique_actions = []
    for a in actions_to_run:
        aid = a.get("id", "")
        if aid not in seen_ids:
            seen_ids.add(aid)
            unique_actions.append(a)
    actions_to_run = unique_actions

    safe_actions = [a for a in actions_to_run if a.get("bucket", "safe") == "safe"]

    # ── 执行前预览（真实执行与 dry-run 都先看一遍会删什么、会跳过什么）──
    print(f"\n准备执行 {len(actions_to_run)} 个操作"
          f"{'（DRY RUN 模式，不会实际删除）' if args.dry_run else ''}\n")
    for action in safe_actions:
        title = action.get("title", action.get("name", "?"))
        est = action.get("estimated_gb", action.get("size_gb", 0))
        print(f"[safe] {title}  预计 ~{est} GB")
        for p in action.get("paths", []):
            ok, reason = is_path_safe(p)
            mark = "[OK]  " if ok else "[SKIP]"
            print(f"  {mark} {p}  ({reason})", flush=True)
        for warn in detect_browser_warnings(action.get("paths", [])):
            print(f"  [提示] {warn}")
        print()

    # 交互确认
    actual_dry_run = args.dry_run
    if safe_actions and not actual_dry_run and not args.yes:
        confirmed = session.confirm_actions(safe_actions, action_type="删除")
        if confirmed == "dry":
            actual_dry_run = True
            print("\n** 切换到 DRY RUN 模式 — 不会实际删除 **\n")
        elif not confirmed:
            session.save()
            sys.exit(0)

    if safe_actions and not actual_dry_run:
        session.log_cleanup_start(safe_actions)

    results = []
    total_freed = 0.0

    for action in actions_to_run:
        bucket = action.get("bucket", "safe")
        title = action.get("title", action.get("name", "unknown"))
        aid = action.get("id", "")
        est = action.get("estimated_gb", action.get("size_gb", 0))
        drive = aid.split("-")[0] if "-" in aid else "C"

        print(f"\n[{bucket}] {title}")
        print(f"  ID: {aid}  预计 ~{est} GB")

        if bucket != "safe":
            print(f"  [SKIP] {bucket} 桶不自动执行，需手动处理")
            print(f"  指引: {action.get('action', '')}")
            results.append({
                "name": title, "action_id": aid, "bucket": bucket,
                "status": "skipped",
                "message": f"{bucket} 桶操作不自动执行",
                "guidance": action.get("action", ""),
            })
            continue

        if actual_dry_run:
            result = execute_special_action(action, drive, dry_run=True)
            results.append(result)
            continue

        result = execute_special_action(action, drive, dry_run=False)
        result["bucket"] = bucket
        result["status"] = ("executed" if not result.get("errors")
                            else "partial")
        results.append(result)

        freed = result.get("freed_gb", 0)
        total_freed += freed
        print(f"  完成: 预计 ~{est} GB → 实际释放 {freed} GB, "
              f"删除 {result.get('removed_items', 0)} 项")
        locked = result.get("locked_skipped", 0)
        if locked:
            print(f"  [提示] {locked} 个文件被占用/无权限跳过 — "
                  f"关闭相关应用后重跑可释放更多")
        for err in (result.get("errors") or [])[:3]:
            print(f"  [WARN] {err}")

    # ── 日志：带时间戳，dry-run 与真实执行分开，绝不互相覆盖 ──
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    prefix = "cleanup_dryrun" if actual_dry_run else "cleanup"
    log = {
        "cleanup_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total_freed_gb": round(total_freed, 2),
        "action_count": len(results),
        "dry_run": bool(actual_dry_run),
        "results": results,
    }
    log_path = log_dir / f"{prefix}_{ts}.json"
    log_path.write_text(json.dumps(log, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    # 稳定指针文件，便于程序化查找最新一次真实执行
    if not actual_dry_run:
        (log_dir / "cleanup_log_latest.json").write_text(
            json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")

    if not actual_dry_run:
        session.log_cleanup_result(results)
    session.save()

    session.print_cleanup_summary(results)
    print(f"\n日志: {log_path.resolve()}")
    print(f"会话日志: {session.log_path}")
    print("=== CLEANUP COMPLETE ==="
          f"{' (DRY RUN)' if actual_dry_run else ''} "
          f"freed={total_freed:.2f}GB log={log_path.resolve()}")


if __name__ == "__main__":
    main()
