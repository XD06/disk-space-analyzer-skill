"""execute_migration.py — 安全执行文件迁移/归档操作

从 cleanup_plan.json 或手动指定的迁移任务中执行文件移动操作。
与 execute_cleanup.py 互补：cleanup 负责"删除可重建数据"，
migration 负责"把有用但占地方的数据搬到其他盘"。

安全机制：
  - 源路径校验：只迁移用户数据，不碰系统文件
  - 目标空间检查：迁移前检查目标盘剩余空间是否充足
  - 进程检查：迁移前检测相关应用是否在运行
  - 前后空间记录：记录源盘和目标盘的可用空间变化
  - 结构化日志：所有操作写入 migration_log.json
  - 路径映射表：记录原路径 -> 新路径，支持回滚
  - Dry-run：--dry-run 模式预览不移动

支持的操作类型：
  - move     : 移动目录/文件到目标盘
  - archive  : 压缩归档后移动（zip），原目录可选保留或删除
  - symlink  : 移动后在原位置创建符号链接（需管理员权限）

用法:
  python execute_migration.py cleanup_plan.json --action-ids "C-migrate-chat-xxx" --target-drive D
  python execute_migration.py cleanup_plan.json --bucket recommended --target-drive D --dry-run
  python execute_migration.py --source "C:\\Users\\x\\WeChat Files" --target "D:\\WeChat Files" --mode move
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


# ─── 安全边界 ──────────────────────────────────────────────────

# 允许迁移的源路径模式（用户数据区域）
MIGRATABLE_SOURCE_PATTERNS = [
    "users\\",           # 用户目录下的所有内容
    "programdata\\",     # ProgramData 下的应用数据
]

# 永远不迁移的路径模式
FORBIDDEN_MIGRATE_PATTERNS = [
    "\\windows\\",
    "\\system32\\",
    "\\winsxs\\",
    "\\driverstore\\",
    "\\program files\\windowsapps\\",
    "$recycle.bin",
    "\\program files\\",
    "\\program files (x86)\\",
    "pagefile.sys",
    "hiberfil.sys",
    "swapfile.sys",
    ".vhdx",
    ".vhd",
]

# 不迁移但需要应用内操作的场景（打印指引而非自动迁移）
APP_MIGRATION_GUIDE = {
    "wechat": {
        "app_name": "微信",
        "guide": (
            "1. 打开微信 -> 设置 -> 文件管理 -> 更改\n"
            "2. 选择新路径（如 D:\\WeChat Files）\n"
            "3. 微信会自动迁移历史文件\n"
            "4. 迁移完成后删除旧目录"
        ),
    },
    "xwechat": {
        "app_name": "微信4.0",
        "guide": (
            "1. 打开微信 -> 设置 -> 文件管理 -> 更改\n"
            "2. 选择新路径\n"
            "3. 等待自动迁移完成"
        ),
    },
    "tencent files": {
        "app_name": "QQ",
        "guide": (
            "1. 打开 QQ -> 设置 -> 文件管理 -> 个人文件夹\n"
            "2. 点击迁移或更改目录\n"
            "3. 选择新路径"
        ),
    },
    "wxwork": {
        "app_name": "企业微信",
        "guide": (
            "1. 打开企业微信 -> 设置 -> 文件管理\n"
            "2. 更改文件保存位置到新路径"
        ),
    },
    "steamapps": {
        "app_name": "Steam",
        "guide": (
            "1. 打开 Steam -> 设置 -> 存储\n"
            "2. 添加目标盘作为新的库文件夹\n"
            "3. 右键游戏 -> 属性 -> 本地文件 -> 移动到其他库"
        ),
    },
    "epic games": {
        "app_name": "Epic Games",
        "guide": (
            "1. 打开 Epic Games Launcher -> 设置\n"
            "2. 修改游戏安装路径\n"
            "3. 或使用 Epic 的验证游戏文件功能迁移"
        ),
    },
}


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


def get_dir_size_gb(path: str) -> float:
    """递归计算目录大小 (GB)。"""
    try:
        total = 0
        for dirpath, _dirnames, filenames in os.walk(path):
            for f in filenames:
                fp = os.path.join(dirpath, f)
                try:
                    total += os.path.getsize(fp)
                except (OSError, PermissionError):
                    pass
        return round(total / (1024 ** 3), 2)
    except Exception:
        return 0.0


def is_migratable_source(path: str) -> tuple[bool, str, bool]:
    """检查源路径是否可以迁移。返回 (可迁移, 原因, 需要应用内操作)。"""
    lower = path.lower()

    # 检查禁止列表
    for pattern in FORBIDDEN_MIGRATE_PATTERNS:
        if pattern in lower:
            return False, f"路径匹配禁止迁移模式: {pattern}", False

    # 检查是否是需要应用内操作的场景
    for app_key, guide_info in APP_MIGRATION_GUIDE.items():
        if app_key in lower:
            return True, f"需通过{guide_info['app_name']}应用内操作迁移", True

    # 检查是否在允许的源路径模式内
    for pattern in MIGRATABLE_SOURCE_PATTERNS:
        if pattern in lower:
            return True, "用户数据目录，可直接迁移", False

    # 默认不允许（保守策略）
    return False, "路径不在允许迁移的区域内，需手动确认", False


def is_process_running(process_names: list[str]) -> list[str]:
    """检查指定进程是否在运行。"""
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


def check_app_running(path: str) -> list[str]:
    """根据路径推断相关应用，检查是否在运行。"""
    lower = path.lower()
    checks = []
    if any(k in lower for k in ["wechat", "xwechat", "wxwork", "wecom"]):
        checks.extend(["wechat", "wxwork", "wecom"])
    if "tencent files" in lower or "\\qq\\" in lower:
        checks.extend(["qq"])
    if "steam" in lower:
        checks.extend(["steam"])
    if "epic" in lower:
        checks.extend(["epicgameslauncher"])
    if "docker" in lower:
        checks.extend(["docker"])
    return is_process_running(checks) if checks else []


# ─── 迁移执行器 ────────────────────────────────────────────────

def execute_move(source_path: str, target_path: str, use_symlink: bool = False) -> dict:
    """执行目录/文件移动。

    Args:
        source_path: 源路径
        target_path: 目标完整路径
        use_symlink: 是否在原位置创建符号链接（需管理员权限）

    Returns:
        执行结果字典
    """
    result = {
        "operation": "move",
        "source": source_path,
        "target": target_path,
        "moved_size_gb": 0.0,
        "symlink_created": False,
        "errors": [],
    }

    if not os.path.exists(source_path):
        result["errors"].append(f"源路径不存在: {source_path}")
        return result

    # 计算源大小
    if os.path.isdir(source_path):
        result["moved_size_gb"] = get_dir_size_gb(source_path)
    else:
        result["moved_size_gb"] = round(os.path.getsize(source_path) / (1024 ** 3), 2)

    # 确保目标父目录存在
    target_parent = os.path.dirname(target_path)
    if target_parent:
        os.makedirs(target_parent, exist_ok=True)

    # 检查目标是否已存在
    if os.path.exists(target_path):
        result["errors"].append(f"目标路径已存在: {target_path}")
        return result

    try:
        # 执行移动
        if os.path.isdir(source_path):
            shutil.move(source_path, target_path)
        else:
            shutil.move(source_path, target_path)
        result["status"] = "moved"
    except Exception as e:
        result["errors"].append(f"移动失败: {e}")
        result["status"] = "failed"
        return result

    # 可选：创建符号链接
    if use_symlink:
        try:
            # Windows 需要管理员权限或开发者模式
            if os.path.isdir(target_path):
                subprocess.run(
                    ["cmd", "/c", "mklink", "/D", source_path, target_path],
                    capture_output=True, timeout=10
                )
            else:
                subprocess.run(
                    ["cmd", "/c", "mklink", source_path, target_path],
                    capture_output=True, timeout=10
                )
            if os.path.exists(source_path):
                result["symlink_created"] = True
                result["status"] = "moved_with_symlink"
            else:
                result["errors"].append("符号链接创建失败（可能需要管理员权限）")
        except Exception as e:
            result["errors"].append(f"创建符号链接失败: {e}")

    return result


def execute_archive(source_path: str, target_path: str, delete_original: bool = False) -> dict:
    """压缩归档目录/文件后移动到目标位置。

    Args:
        source_path: 源路径
        target_path: 目标 zip 文件路径
        delete_original: 归档后是否删除原目录

    Returns:
        执行结果字典
    """
    result = {
        "operation": "archive",
        "source": source_path,
        "target": target_path,
        "original_size_gb": 0.0,
        "archive_size_gb": 0.0,
        "compression_ratio": 0.0,
        "original_deleted": False,
        "errors": [],
    }

    if not os.path.exists(source_path):
        result["errors"].append(f"源路径不存在: {source_path}")
        return result

    # 计算原始大小
    if os.path.isdir(source_path):
        result["original_size_gb"] = get_dir_size_gb(source_path)
    else:
        result["original_size_gb"] = round(os.path.getsize(source_path) / (1024 ** 3), 2)

    # 确保目标目录存在
    target_parent = os.path.dirname(target_path)
    if target_parent:
        os.makedirs(target_parent, exist_ok=True)

    try:
        # 使用 Python 内置 zipfile 压缩
        import zipfile
        with zipfile.ZipFile(target_path, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            if os.path.isdir(source_path):
                for dirpath, dirnames, filenames in os.walk(source_path):
                    for filename in filenames:
                        file_path = os.path.join(dirpath, filename)
                        arcname = os.path.relpath(file_path, source_path)
                        try:
                            zf.write(file_path, arcname)
                        except (OSError, PermissionError) as e:
                            result["errors"].append(f"跳过文件 {file_path}: {e}")
            else:
                zf.write(source_path, os.path.basename(source_path))

        result["archive_size_gb"] = round(os.path.getsize(target_path) / (1024 ** 3), 2)
        if result["original_size_gb"] > 0:
            result["compression_ratio"] = round(
                1 - result["archive_size_gb"] / result["original_size_gb"], 2
            )
        result["status"] = "archived"

        # 归档后删除原目录
        if delete_original:
            try:
                if os.path.isdir(source_path):
                    shutil.rmtree(source_path)
                else:
                    os.remove(source_path)
                result["original_deleted"] = True
                result["status"] = "archived_and_deleted"
            except Exception as e:
                result["errors"].append(f"归档后删除原目录失败: {e}")

    except Exception as e:
        result["errors"].append(f"归档失败: {e}")
        result["status"] = "failed"

    return result


# ─── 计划驱动的迁移 ────────────────────────────────────────────

def execute_plan_migration(
    plan: dict,
    plan_path: Path,
    target_drive: str,
    action_ids: list[str] | None = None,
    bucket: str | None = None,
    dry_run: bool = False,
    mode: str = "move",
    use_symlink: bool = False,
) -> list[dict]:
    """从 cleanup_plan.json 中提取迁移类动作并执行。"""

    # 收集所有动作
    all_actions = list(plan.get("actions", []) or [])
    buckets = plan.get("buckets", {}) or {}
    for b_actions in buckets.values():
        all_actions.extend(b_actions)

    # 筛选迁移类动作
    migration_actions = []
    for action in all_actions:
        title_lower = action.get("title", "").lower()
        action_text = action.get("action", "").lower()
        is_migration = any(
            kw in title_lower or kw in action_text
            for kw in ["迁移", "migrate", "移动", "move", "归档", "archive", "整理"]
        )
        if not is_migration:
            continue

        if action_ids and action.get("id") not in action_ids:
            continue
        if bucket and action.get("bucket") != bucket:
            continue

        migration_actions.append(action)

    results = []
    for action in migration_actions:
        paths = action.get("paths", [])
        if not paths:
            # 可能是需要应用内操作的场景
            guide = _find_app_guide(action.get("title", "") + " " + action.get("action", ""))
            if guide:
                results.append({
                    "name": action.get("title", ""),
                    "action_id": action.get("id", ""),
                    "status": "manual_guide",
                    "app_name": guide["app_name"],
                    "guide": guide["guide"],
                    "message": "此迁移需在应用内操作，请按指引执行",
                })
            continue

        for source_path in paths:
            result = _execute_single_migration(
                source_path, target_drive, action, dry_run, mode, use_symlink
            )
            results.append(result)

    return results


def _find_app_guide(text: str) -> dict | None:
    """从文本中匹配应用迁移指引。"""
    lower = text.lower()
    for app_key, guide_info in APP_MIGRATION_GUIDE.items():
        if app_key in lower:
            return guide_info
    return None


def _execute_single_migration(
    source_path: str,
    target_drive: str,
    action: dict,
    dry_run: bool,
    mode: str,
    use_symlink: bool,
) -> dict:
    """执行单个路径的迁移。"""

    title = action.get("title", "migration")
    aid = action.get("id", "")
    source_drive = source_path[0].upper() if source_path else "?"
    est_gb = action.get("estimated_gb", 0)

    result = {
        "name": title,
        "action_id": aid,
        "source_drive": source_drive,
        "target_drive": target_drive,
        "estimated_gb": est_gb,
        "source_path": source_path,
        "status": "pending",
        "errors": [],
    }

    # 验证源路径
    can_migrate, reason, needs_app = is_migratable_source(source_path)
    if not can_migrate:
        result["status"] = "skipped"
        result["errors"].append(f"路径不可迁移: {reason}")
        return result

    # 如果需要应用内操作
    if needs_app:
        guide = _find_app_guide(source_path)
        if guide:
            result["status"] = "manual_guide"
            result["app_name"] = guide["app_name"]
            result["guide"] = guide["guide"]
            result["message"] = "此迁移需在应用内操作，请按指引执行"
            return result

    # 检查相关进程
    running = check_app_running(source_path)
    if running:
        result["status"] = "skipped"
        result["errors"].append(f"相关进程正在运行，请先关闭: {', '.join(running)}")
        return result

    # 构建目标路径：保持目录结构
    # C:\Users\x\WeChat Files -> D:\Migrated\Users\x\WeChat Files
    # 或简化为 D:\WeChat Files
    source_path_obj = Path(source_path)
    target_base = f"{target_drive}:\\Migrated"
    # 保留最后两级目录名作为目标名
    if len(source_path_obj.parts) >= 2:
        target_name = "\\".join(source_path_obj.parts[-2:])
    else:
        target_name = source_path_obj.name
    target_path = os.path.join(target_base, target_name)

    if mode == "archive":
        target_path = target_path.rstrip("\\/") + ".zip"

    # 记录源盘和目标盘前后空间
    result["source_free_before_gb"] = get_free_space_gb(source_drive)
    result["target_free_before_gb"] = get_free_space_gb(target_drive)

    if dry_run:
        result["status"] = "dry_run"
        result["target_path"] = target_path
        result["mode"] = mode
        result["message"] = f"[DRY RUN] 将从 {source_path} 迁移到 {target_path}"
        return result

    # 检查目标盘空间
    actual_size = get_dir_size_gb(source_path) if os.path.isdir(source_path) else \
        round(os.path.getsize(source_path) / (1024 ** 3), 2) if os.path.exists(source_path) else 0
    target_free = get_free_space_gb(target_drive)
    needed_gb = actual_size * (0.3 if mode == "archive" else 1.1)  # 归档只需约30%空间
    if target_free < needed_gb:
        result["status"] = "skipped"
        result["errors"].append(
            f"目标盘 {target_drive}: 空间不足 (需要 {needed_gb:.1f} GB, 可用 {target_free:.1f} GB)"
        )
        return result

    # 执行迁移
    if mode == "archive":
        mig_result = execute_archive(source_path, target_path, delete_original=not use_symlink)
    else:
        mig_result = execute_move(source_path, target_path, use_symlink=use_symlink)

    result.update(mig_result)
    result["target_path"] = target_path

    # 记录前后空间
    result["source_free_after_gb"] = get_free_space_gb(source_drive)
    result["target_free_after_gb"] = get_free_space_gb(target_drive)

    if not mig_result.get("errors"):
        result["status"] = "migrated"
    else:
        result["status"] = "partial" if mig_result.get("status") != "failed" else "failed"

    return result


# ─── 主入口 ────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="安全执行文件迁移/归档操作")
    parser.add_argument("plan_json", nargs="?", default="",
                        help="cleanup_plan.json 路径（可选，也可用 --source 手动指定）")
    parser.add_argument("--action-ids", default="", help="要执行的 action ID 列表，逗号分隔")
    parser.add_argument("--bucket", default="", help="执行整个桶的迁移动作")
    parser.add_argument("--target-drive", default="D", help="目标盘符（默认 D）")
    parser.add_argument("--mode", choices=["move", "archive"], default="move",
                        help="迁移模式：move=直接移动，archive=压缩归档")
    parser.add_argument("--symlink", action="store_true",
                        help="移动后在原位置创建符号链接（需管理员权限）")
    parser.add_argument("--dry-run", action="store_true",
                        help="只打印将要执行的操作，不实际移动")
    parser.add_argument("--yes", "-y", action="store_true",
                        help="跳过交互确认（用于自动化场景，谨慎使用）")
    parser.add_argument("--source", default="",
                        help="手动指定源路径（不使用 plan_json 时）")
    parser.add_argument("--target", default="",
                        help="手动指定目标路径（配合 --source 使用）")
    parser.add_argument("--log-dir", default=None,
                        help="日志输出目录（默认与 plan_json 同目录）")
    args = parser.parse_args()

    # 手动模式
    if args.source:
        if not os.path.exists(args.source):
            print(f"[ERROR] 源路径不存在: {args.source}")
            sys.exit(1)

        log_dir = Path(args.log_dir) if args.log_dir else Path(".")
        session = SessionLogger(log_dir)

        target_path = args.target or os.path.join(
            f"{args.target_drive}:\\Migrated",
            Path(args.source).name
        )
        if args.mode == "archive" and not target_path.endswith(".zip"):
            target_path += ".zip"

        source_drive = args.source[0].upper()

        # 交互确认：迁移前必须让用户知道
        actual_dry_run = args.dry_run
        if not actual_dry_run and not args.yes:
            preview_action = {
                "title": f"迁移 {Path(args.source).name}",
                "paths": [args.source],
                "estimated_gb": 0,
                "bucket": args.mode,
            }
            confirmed = session.confirm_actions([preview_action], action_type="迁移", show_paths=True)
            if confirmed == "dry":
                actual_dry_run = True
            elif not confirmed:
                session.save()
                sys.exit(0)

        print(f"\n准备迁移: {args.source}")
        print(f"  -> {target_path}")
        print(f"  模式: {args.mode}")
        if actual_dry_run:
            print("  [DRY RUN] 不会实际移动")

        source_free_before = get_free_space_gb(source_drive)
        target_free_before = get_free_space_gb(args.target_drive)

        if not actual_dry_run:
            session.log_migration_start(
                [{"title": f"迁移 {Path(args.source).name}", "paths": [args.source]}],
                args.target_drive
            )
            if args.mode == "archive":
                result = execute_archive(args.source, target_path, delete_original=True)
            else:
                result = execute_move(args.source, target_path, use_symlink=args.symlink)
            result["name"] = "manual_migration"
            result["action_id"] = "manual"
            result["source_drive"] = source_drive
            result["target_drive"] = args.target_drive
            result["source_free_before_gb"] = source_free_before
            result["source_free_after_gb"] = get_free_space_gb(source_drive)
            result["target_free_before_gb"] = target_free_before
            result["target_free_after_gb"] = get_free_space_gb(args.target_drive)
            results = [result]
        else:
            results = [{
                "name": "manual_migration",
                "action_id": "manual",
                "status": "dry_run",
                "source": args.source,
                "target": target_path,
                "mode": args.mode,
                "source_drive": source_drive,
                "target_drive": args.target_drive,
                "source_free_before_gb": source_free_before,
                "target_free_before_gb": target_free_before,
            }]
    else:
        # 计划驱动模式
        if not args.plan_json:
            print("用法: python execute_migration.py cleanup_plan.json --target-drive D")
            print("  或: python execute_migration.py --source 'C:\\path' --target-drive D")
            sys.exit(1)

        plan = load_json(args.plan_json)
        plan_path = Path(args.plan_json)
        log_dir = Path(args.log_dir) if args.log_dir else plan_path.parent
        session = SessionLogger(log_dir)

        action_ids = [aid.strip() for aid in args.action_ids.split(",") if aid.strip()] if args.action_ids else None
        bucket = args.bucket if args.bucket else None

        print(f"准备从计划中提取迁移动作...")
        print(f"  目标盘: {args.target_drive}:")
        print(f"  模式: {args.mode}")
        if action_ids:
            print(f"  指定动作: {action_ids}")
        if bucket:
            print(f"  桶: {bucket}")

        # 先收集迁移动作用于交互确认
        all_actions = list(plan.get("actions", []) or [])
        buckets = plan.get("buckets", {}) or {}
        for b_actions in buckets.values():
            all_actions.extend(b_actions)

        mig_actions = []
        for action in all_actions:
            title_lower = action.get("title", "").lower()
            action_text = action.get("action", "").lower()
            is_migration = any(
                kw in title_lower or kw in action_text
                for kw in ["迁移", "migrate", "移动", "move", "归档", "archive", "整理"]
            )
            if not is_migration:
                continue
            if action_ids and action.get("id") not in action_ids:
                continue
            if bucket and action.get("bucket") != bucket:
                continue
            mig_actions.append(action)

        # 交互确认：迁移前必须让用户知道
        actual_dry_run = args.dry_run
        if mig_actions and not actual_dry_run and not args.yes:
            confirmed = session.confirm_actions(mig_actions, action_type="迁移", show_paths=True)
            if confirmed == "dry":
                actual_dry_run = True
            elif not confirmed:
                session.save()
                sys.exit(0)

        if actual_dry_run:
            print("  [DRY RUN] 不会实际移动")
        print()

        if not actual_dry_run and mig_actions:
            session.log_migration_start(mig_actions, args.target_drive)

        results = execute_plan_migration(
            plan, plan_path, args.target_drive,
            action_ids=action_ids, bucket=bucket,
            dry_run=actual_dry_run, mode=args.mode,
            use_symlink=args.symlink,
        )

    # 输出结果
    print(f"\n{'='*60}")
    total_moved = 0.0
    manual_guides = 0
    errors_count = 0

    for r in results:
        status = r.get("status", "unknown")
        name = r.get("name", "")
        print(f"\n[{status.upper()}] {name}")

        if status == "manual_guide":
            app_name = r.get("app_name", "")
            guide = r.get("guide", "")
            print(f"  需在 {app_name} 应用内操作:")
            for line in guide.split("\n"):
                print(f"    {line}")
            manual_guides += 1
            continue

        if status == "dry_run":
            print(f"  源: {r.get('source', r.get('source_path', ''))}")
            print(f"  目标: {r.get('target', r.get('target_path', ''))}")
            print(f"  模式: {r.get('mode', args.mode)}")
            continue

        if status in ("migrated", "moved", "moved_with_symlink", "archived", "archived_and_deleted"):
            moved_gb = r.get("moved_size_gb", r.get("original_size_gb", 0))
            total_moved += moved_gb
            print(f"  迁移大小: {moved_gb:.2f} GB")
            print(f"  源: {r.get('source', r.get('source_path', ''))}")
            print(f"  目标: {r.get('target', r.get('target_path', ''))}")
            if r.get("symlink_created"):
                print(f"  [OK] 已创建符号链接")
            if r.get("compression_ratio"):
                print(f"  压缩率: {r['compression_ratio']:.0%}")
            if r.get("original_deleted"):
                print(f"  [OK] 原目录已删除")
            sfb = r.get("source_free_before_gb", 0)
            sfa = r.get("source_free_after_gb", 0)
            tfb = r.get("target_free_before_gb", 0)
            tfa = r.get("target_free_after_gb", 0)
            print(f"  源盘空间: {sfb:.1f} -> {sfa:.1f} GB (+{max(0,sfa-sfb):.1f})")
            print(f"  目标盘空间: {tfb:.1f} -> {tfa:.1f} GB (-{max(0,tfb-tfa):.1f})")
        elif status == "skipped":
            for err in r.get("errors", []):
                print(f"  [SKIP] {err}")
            errors_count += 1
        elif status == "failed":
            for err in r.get("errors", []):
                print(f"  [FAIL] {err}")
            errors_count += 1
        elif status == "partial":
            moved_gb = r.get("moved_size_gb", 0)
            total_moved += moved_gb
            print(f"  部分完成，迁移大小: {moved_gb:.2f} GB")
            for err in r.get("errors", []):
                print(f"  [WARN] {err}")

    # 写日志
    log = {
        "migration_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "target_drive": args.target_drive,
        "mode": args.mode,
        "total_moved_gb": round(total_moved, 2),
        "manual_guide_count": manual_guides,
        "action_count": len(results),
        "dry_run": actual_dry_run,
        "results": results,
    }

    log_path = log_dir / "migration_log.json"
    log_path.write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")

    # 记录到会话日志
    if not actual_dry_run:
        session.log_migration_result(results)
    session.save()

    # 打印人类可读摘要
    session.print_migration_summary(results)
    if not actual_dry_run:
        session.notify(f"迁移日志已写入: {log_path}", "info")
        session.notify(f"会话日志已写入: {session.log_path}", "info")


if __name__ == "__main__":
    main()
