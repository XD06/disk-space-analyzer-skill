"""execute_cleanup.py — 安全执行确认的清理操作

从 cleanup_plan.json 中按 action ID 执行确认的操作。
只执行 safe 桶的操作；recommended/archive/deep 桶只打印操作指引，不自动执行。

安全机制：
  - 路径白名单校验：只允许删除已知安全根路径下的文件
  - 前后空间记录：每个操作前后记录磁盘可用空间
  - 结构化日志：所有操作写入 cleanup_log.json + session_log.json
  - 禁止列表：永远不触碰用户数据、系统文件、虚拟磁盘
  - 交互确认：删除前必须向用户展示操作清单并确认（--yes 跳过）
  - 人类可读摘要：执行后打印每项操作的结果和磁盘空间变化

用法:
  python execute_cleanup.py cleanup_plan.json --action-ids c-safe-xxx,c-safe-yyy
  python execute_cleanup.py cleanup_plan.json --bucket safe
  python execute_cleanup.py cleanup_plan.json --bucket safe --dry-run
  python execute_cleanup.py cleanup_plan.json --bucket safe --yes  # 跳过确认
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

# 同目录导入 session_log
sys.path.insert(0, str(Path(__file__).parent))
from session_log import SessionLogger


# ─── 安全白名单 ──────────────────────────────────────────────

# safe 桶允许直接删除的路径前缀（仅用户级，不含系统目录）
SAFE_PATH_PREFIXES = [
    os.environ.get("TEMP", ""),                          # 用户 Temp
    os.path.join(os.environ.get("LOCALAPPDATA", ""), "Temp"),  # LocalAppData\Temp
    r"C:\Windows\Temp",
    # 浏览器缓存子目录（必须在浏览器目录内且名为 Cache/Code Cache/GPUCache 等）
]

# 浏览器缓存目录名
BROWSER_CACHE_NAMES = {"cache", "code cache", "gpucache", "shadercache", "shader cache", "cachestorage"}

# 永远不删除的路径模式
FORBIDDEN_PATTERNS = [
    "\\cookies", "\\local storage", "\\login data", "\\extensions",
    "\\winsxs\\", "\\system32\\", "\\driverstore\\",
    ".vhdx", ".vhd",
    "\\desktop\\", "\\documents\\", "\\pictures\\", "\\source\\",
]


def load_json(path: str) -> dict:
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def get_free_space_gb(drive_letter: str) -> float:
    """获取指定盘符的可用空间 (GB)。"""
    try:
        import ctypes
        free_bytes = ctypes.c_ulonglong(0)
        ctypes.windll.kernel32.GetDiskFreeSpaceExW(
            ctypes.c_wchar_p(f"{drive_letter}:\\"), None, None, ctypes.byref(free_bytes)
        )
        return round(free_bytes.value / (1024 ** 3), 2)
    except Exception:
        return 0.0


def is_path_safe(path: str) -> tuple[bool, str]:
    """检查路径是否在安全白名单内。返回 (是否安全, 原因)。"""
    lower = path.lower()

    # 检查禁止列表
    for pattern in FORBIDDEN_PATTERNS:
        if pattern in lower:
            return False, f"路径匹配禁止模式: {pattern}"

    # 检查白名单前缀
    for prefix in SAFE_PATH_PREFIXES:
        if lower.startswith(prefix.lower()):
            return True, "在安全路径前缀内"

    # 检查浏览器缓存：路径在浏览器目录下且目录名是缓存名
    parts = lower.replace("/", "\\").split("\\")
    if any(name in BROWSER_CACHE_NAMES for name in parts):
        browser_keywords = ["chrome", "edge", "chromium", "firefox", "brave", "vivaldi"]
        if any(kw in lower for kw in browser_keywords):
            return True, "浏览器缓存目录"

    # 检查包管理器缓存
    cache_keywords = ["npm-cache", "pip\\cache", "pip-cache", "uv\\cache", "uv-cache",
                      "yarn\\cache", "yarn-cache", "pnpm\\cache", "pnpm-store", "pnpm-cache",
                      "go-build", "cargo\\registry\\cache"]
    if any(kw in lower for kw in cache_keywords):
        return True, "包管理器缓存"

    # 检查回收站
    if "$recycle.bin" in lower:
        return True, "回收站"

    return False, "不在安全白名单内"


def is_process_running(process_names: list[str]) -> list[str]:
    """检查指定进程是否在运行，返回正在运行的进程名列表。"""
    running = []
    try:
        result = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, timeout=10
        )
        for line in result.stdout.lower():
            for name in process_names:
                if name in line and name not in running:
                    running.append(name)
    except Exception:
        pass
    return running


# ─── 执行器 ──────────────────────────────────────────────────

def execute_safe_action(action: dict, drive: str) -> dict:
    """执行一个 safe 桶操作。返回执行结果。"""
    paths = action.get("paths", [])
    title = action.get("title", "unknown")
    result = {
        "name": title,
        "action_id": action.get("id", ""),
        "paths": paths,
        "freed_gb": 0.0,
        "removed_items": 0,
        "skipped_items": 0,
        "errors": [],
    }

    # 先验证所有路径
    unsafe_paths = []
    safe_paths = []
    for p in paths:
        ok, reason = is_path_safe(p)
        if ok:
            safe_paths.append(p)
        else:
            unsafe_paths.append({"path": p, "reason": reason})

    if unsafe_paths:
        result["errors"].append(f"跳过不安全路径: {json.dumps(unsafe_paths, ensure_ascii=False)}")
        result["skipped_items"] += len(unsafe_paths)

    if not safe_paths:
        result["errors"].append("没有可执行的安全路径")
        return result

    # 检查相关进程
    app_closed = action.get("requires_app_closed", [])
    if app_closed:
        # 映射应用名到进程名
        process_map = {
            "wechat": ["wechat"], "qq": ["qq"], "wxwork": ["wxwork"],
            "wsl/docker/vm": ["wsl", "docker"],
        }
        check_names = []
        for app in app_closed:
            for key, procs in process_map.items():
                if key in app.lower():
                    check_names.extend(procs)
        if check_names:
            running = is_process_running(check_names)
            if running:
                result["errors"].append(f"相关进程正在运行，跳过: {', '.join(running)}")
                result["skipped_items"] += len(safe_paths)
                return result

    # 记录前空间
    free_before = get_free_space_gb(drive)
    result["free_before_gb"] = free_before

    # 执行删除
    for p in safe_paths:
        try:
            if not os.path.exists(p):
                result["skipped_items"] += 1
                continue
            if os.path.isdir(p):
                # 删除目录内容但保留目录本身
                for item in os.listdir(p):
                    item_path = os.path.join(p, item)
                    try:
                        if os.path.isdir(item_path):
                            shutil.rmtree(item_path, ignore_errors=True)
                        else:
                            os.remove(item_path)
                        result["removed_items"] += 1
                    except Exception as e:
                        result["skipped_items"] += 1
                        result["errors"].append(f"无法删除 {item_path}: {e}")
            else:
                os.remove(p)
                result["removed_items"] += 1
        except Exception as e:
            result["skipped_items"] += 1
            result["errors"].append(f"无法处理 {p}: {e}")

    # 记录后空间
    free_after = get_free_space_gb(drive)
    result["free_after_gb"] = free_after
    result["freed_gb"] = round(max(0, free_after - free_before), 2)

    return result


def execute_special_action(action: dict, drive: str) -> dict:
    """执行特殊 safe 操作（回收站、npm cache 等）。"""
    title = action.get("title", "unknown")
    cmd = action.get("cmd", "")
    result = {
        "name": title,
        "action_id": action.get("id", ""),
        "paths": action.get("paths", []),
        "freed_gb": 0.0,
        "removed_items": 0,
        "skipped_items": 0,
        "errors": [],
    }

    free_before = get_free_space_gb(drive)

    # 回收站
    if "recyclebin" in cmd.lower() or "回收站" in title:
        try:
            subprocess.run(["powershell", "-Command", "Clear-RecycleBin -Force"],
                         capture_output=True, timeout=30)
            result["removed_items"] = 1
        except Exception as e:
            result["errors"].append(f"清空回收站失败: {e}")

    # npm cache
    elif "npm cache clean" in cmd:
        try:
            subprocess.run(["npm", "cache", "clean", "--force"],
                         capture_output=True, timeout=60)
            result["removed_items"] = 1
        except Exception as e:
            result["errors"].append(f"npm cache clean 失败: {e}")

    # pip cache
    elif "pip cache purge" in cmd:
        try:
            subprocess.run(["pip", "cache", "purge"],
                         capture_output=True, timeout=60)
            result["removed_items"] = 1
        except Exception as e:
            result["errors"].append(f"pip cache purge 失败: {e}")

    # uv cache
    elif "uv cache clean" in cmd:
        try:
            subprocess.run(["uv", "cache", "clean"],
                         capture_output=True, timeout=60)
            result["removed_items"] = 1
        except Exception as e:
            result["errors"].append(f"uv cache clean 失败: {e}")

    else:
        # 通用路径删除
        return execute_safe_action(action, drive)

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

    # 初始化会话日志
    session = SessionLogger(log_dir)

    # 收集要执行的 actions
    actions_to_run = []

    if args.action_ids:
        id_set = {aid.strip() for aid in args.action_ids.split(",") if aid.strip()}
        all_actions = plan.get("actions", []) or []
        # 也检查 buckets
        buckets = plan.get("buckets", {}) or {}
        for bucket_actions in buckets.values():
            all_actions.extend(bucket_actions)
        for action in all_actions:
            if action.get("id") in id_set:
                actions_to_run.append(action)

    if args.bucket:
        bucket_actions = (plan.get("buckets", {}) or {}).get(args.bucket, [])
        actions_to_run.extend(bucket_actions)

    if not actions_to_run:
        print("没有找到匹配的操作。请用 --action-ids 或 --bucket 指定。")
        sys.exit(1)

    # 去重
    seen_ids = set()
    unique_actions = []
    for a in actions_to_run:
        aid = a.get("id", "")
        if aid not in seen_ids:
            seen_ids.add(aid)
            unique_actions.append(a)
    actions_to_run = unique_actions

    # 筛选出实际会执行的 safe 动作（用于确认）
    safe_actions = [a for a in actions_to_run if a.get("bucket", "safe") == "safe"]

    # 交互确认：删除前必须让用户知道并确认
    actual_dry_run = args.dry_run
    if safe_actions and not actual_dry_run and not args.yes:
        confirmed = session.confirm_actions(safe_actions, action_type="删除")
        if confirmed == "dry":
            actual_dry_run = True
        elif not confirmed:
            session.save()
            sys.exit(0)

    if safe_actions:
        session.log_cleanup_start(safe_actions if not actual_dry_run else [])

    print(f"\n准备执行 {len(actions_to_run)} 个操作...")
    if actual_dry_run:
        print("** DRY RUN 模式 — 不会实际删除 **\n")

    results = []
    total_freed = 0.0

    for action in actions_to_run:
        bucket = action.get("bucket", "safe")
        title = action.get("title", "unknown")
        aid = action.get("id", "")
        est = action.get("estimated_gb", 0)
        drive = aid.split("-")[0] if "-" in aid else "C"

        print(f"\n[{bucket}] {title}")
        print(f"  ID: {aid}")
        print(f"  预估释放: {est} GB")

        if bucket != "safe":
            print(f"  [SKIP] 跳过（{bucket} 桶不自动执行，需手动处理）")
            print(f"  操作指引: {action.get('action', '')}")
            results.append({
                "name": title,
                "action_id": aid,
                "bucket": bucket,
                "status": "skipped",
                "message": f"{bucket} 桶操作不自动执行",
                "guidance": action.get("action", ""),
            })
            continue

        if actual_dry_run:
            print(f"  [DRY RUN] 将执行: {action.get('action', '')}")
            for p in action.get("paths", []):
                ok, reason = is_path_safe(p)
                mark = "[OK]" if ok else "[SKIP]"
                print(f"    {mark} {p} ({reason})")
            results.append({
                "name": title,
                "action_id": aid,
                "bucket": bucket,
                "status": "dry_run",
                "paths": action.get("paths", []),
            })
            continue

        # 实际执行
        result = execute_special_action(action, drive)
        result["bucket"] = bucket
        result["status"] = "executed" if not result.get("errors") else "partial"
        results.append(result)

        freed = result.get("freed_gb", 0)
        total_freed += freed
        removed = result.get("removed_items", 0)
        print(f"  完成: 释放 {freed} GB, 删除 {removed} 项")
        if result.get("errors"):
            for err in result["errors"][:3]:
                print(f"  [WARN] {err}")

    # 写日志
    log = {
        "cleanup_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total_freed_gb": round(total_freed, 2),
        "action_count": len(results),
        "dry_run": args.dry_run,
        "results": results,
    }

    log_path = log_dir / "cleanup_log.json"
    log_path.write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")

    # 记录到会话日志
    if not actual_dry_run:
        session.log_cleanup_result(results)
    session.save()

    # 打印人类可读摘要
    session.print_cleanup_summary(results)
    if not actual_dry_run:
        session.notify(f"清理日志已写入: {log_path}", "info")
        session.notify(f"会话日志已写入: {session.log_path}", "info")


if __name__ == "__main__":
    main()
