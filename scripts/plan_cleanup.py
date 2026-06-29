"""Generate a decision-oriented Windows cleanup plan from scan results.

Input can be either:
  - all_drives_scan.json from scan_all_drives.ps1
  - a single-drive scan_data.json from scan_disk.ps1

The output is a JSON plan with safe/recommended/deep buckets. It does not delete
anything. The agent should present the plan to the user and execute only after
confirmation.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def load_json(path: Path) -> dict:
    with path.open(encoding="utf-8-sig") as f:
        return json.load(f)


def gb(value) -> float:
    try:
        return round(float(value), 2)
    except Exception:
        return 0.0


def make_action(action_id, title, bucket, risk, estimated_gb, why, user_question, action, paths=None, requires_admin=False, requires_app_closed=None, rollback=""):
    return {
        "id": action_id,
        "title": title,
        "bucket": bucket,
        "risk": risk,
        "estimated_gb": gb(estimated_gb),
        "why": why,
        "user_question": user_question,
        "action": action,
        "requires_admin": bool(requires_admin),
        "requires_app_closed": requires_app_closed or [],
        "rollback": rollback,
        "paths": paths or [],
    }


def normalize_input(data: dict, source: Path) -> list[dict]:
    if "drives" in data:
        base_dir = source.parent
        drives = []
        for d in data.get("drives", []):
            scan_json = d.get("scan_json")
            scan_data = {}
            if scan_json:
                scan_path = Path(scan_json)
                if not scan_path.is_absolute():
                    # 尝试多种路径解析策略
                    candidates = [
                        base_dir / scan_path,           # 相对于 all_drives_scan.json 目录
                        scan_path,                       # 相对于当前工作目录
                        base_dir.parent / scan_path,    # 相对于父目录（兼容旧格式 .\dir\...）
                    ]
                    for cand in candidates:
                        if cand.exists():
                            scan_path = cand.resolve()
                            break
                if scan_path.exists():
                    scan_data = load_json(scan_path)
                    d["scan_json"] = str(scan_path)
            drives.append({"summary": d, "scan": scan_data})
        return drives
    drive = data.get("meta", {}).get("drive", source.stem)
    return [{"summary": {"drive": drive, **data.get("drive_info", {})}, "scan": data}]


def large_files(scan: dict) -> list[dict]:
    return scan.get("large_files") or []


def categories(scan: dict) -> list[dict]:
    return scan.get("categories") or []


def path_contains(path: str, *tokens: str) -> bool:
    lower = path.lower()
    return any(t.lower() in lower for t in tokens)


def build_plan(data: dict, source: Path) -> dict:
    drives = normalize_input(data, source)
    actions = []
    questions = []

    # 提取 archive 桶的迁移/归档动作标记，供 execute_migration.py 使用

    roomy_drives = []
    tight_drives = []
    for item in drives:
        summary = item["summary"]
        drive = summary.get("drive", "?")
        free = gb(summary.get("free_gb"))
        used_pct = gb(summary.get("pct_used"))
        if free > 50 and used_pct < 80:
            roomy_drives.append(drive)
        if free < 15 or used_pct > 90:
            tight_drives.append(drive)

    if tight_drives and roomy_drives:
        questions.append({
            "id": "migration-target",
            "question": f"{', '.join(tight_drives)} 盘空间紧张，{', '.join(roomy_drives)} 盘较宽裕；是否允许把下载、聊天文件、游戏库或模型迁移到宽裕盘？",
            "why": "多盘不均衡时，迁移通常比继续删除更安全、释放更持久。",
        })

    for item in drives:
        summary = item["summary"]
        scan = item["scan"]
        drive = summary.get("drive", "?")
        files = large_files(scan)
        cats = categories(scan)

        # Existing AI recommendations are reused as initial safe/recommended/deep hints.
        rec = scan.get("recommendations") or {}
        for r in rec.get("safe", []):
            actions.append(make_action(
                f"{drive}-safe-{slug(r.get('name', 'cleanup'))}",
                r.get("name", "Safe cleanup"),
                "safe",
                "safe",
                r.get("size_gb", 0),
                "扫描结果识别到可重建缓存、临时文件或旧安装包。",
                "是否执行保守清理？",
                r.get("cmd", "执行对应安全清理命令。"),
                paths=r.get("paths"),
            ))
        for r in rec.get("recommended", []):
            actions.append(make_action(
                f"{drive}-recommended-{slug(r.get('name', 'optimize'))}",
                r.get("name", "Recommended optimization"),
                "recommended",
                "confirm",
                r.get("size_gb", 0),
                "这类项目通常可以优化，但需要确认是否仍在使用。",
                "你是否还在使用相关软件/环境？是否接受关闭后处理？",
                r.get("cmd", "确认后执行优化。"),
                paths=r.get("paths"),
            ))
        for r in rec.get("archive", []):
            actions.append(make_action(
                f"{drive}-archive-{slug(r.get('name', 'archive'))}",
                r.get("name", "Archive/consolidate"),
                "archive",
                "confirm",
                r.get("size_gb", 0),
                "这类项目可以归档或整合，减少重复占用。",
                "这些文件是否还需要在本盘？是否可以归档压缩或迁移到其他盘？",
                r.get("cmd", "压缩归档或迁移到其他盘。"),
                paths=r.get("paths"),
                rollback="归档后可解压恢复；迁移可在原位置创建符号链接。",
            ))
        for r in rec.get("deep", []):
            actions.append(make_action(
                f"{drive}-deep-{slug(r.get('name', 'system'))}",
                r.get("name", "System optimization"),
                "deep",
                "admin",
                r.get("size_gb", 0),
                "这是系统级空间，需要理解影响后再处理。",
                "是否接受改变系统行为，或希望只保留建议不执行？",
                r.get("cmd", "按系统设置或管理员命令处理。"),
                paths=r.get("paths"),
                requires_admin=True,
            ))

        for f in files:
            path = f.get("path", "")
            size = gb(f.get("size_gb"))
            if size <= 0:
                continue
            lower = path.lower()
            if lower.endswith(("hiberfil.sys", "pagefile.sys", "swapfile.sys")):
                continue
            if "\\program files\\wsl\\" in lower:
                continue
            if lower.endswith((".vhdx", ".vhd")) or "docker" in lower or "\\wsl" in lower:
                actions.append(make_action(
                    f"{drive}-virtual-disk-{slug(path)}",
                    "压缩虚拟磁盘空间",
                    "recommended",
                    "confirm",
                    round(size * 0.3, 2),
                    "WSL/Docker/虚拟机磁盘常有可回收空洞空间，但不能直接删除本体。",
                    "这个 WSL/Docker/虚拟机环境还在用吗？是否接受关闭相关进程后压缩？",
                    "关闭相关环境后执行 compact/prune/应用内压缩流程。",
                    [path],
                    requires_app_closed=["WSL/Docker/VM"],
                    rollback="压缩不可逆但不删除数据；删除镜像/容器前需要另行确认。",
                ))
            elif path_contains(path, "wechat files", "xwechat", "tencent files", "wxwork"):
                actions.append(make_action(
                    f"{drive}-chat-migrate-{slug(path)}",
                    "迁移聊天文件",
                    "recommended",
                    "confirm",
                    size,
                    "聊天软件文件常驻 C 盘会持续膨胀，迁移比删除更安全。",
                    "这些聊天文件是否需要保留？是否可以迁移到空间更大的盘？",
                    "关闭聊天软件后，使用应用设置迁移文件目录或生成迁移步骤。",
                    [path],
                    requires_app_closed=["WeChat/QQ/WXWork"],
                    rollback="迁移前记录原路径；失败时改回应用内文件保存位置。",
                ))
            elif path_contains(path, "downloads", "desktop") and size > 1:
                actions.append(make_action(
                    f"{drive}-user-files-review-{slug(path)}",
                    "整理下载/桌面大文件",
                    "recommended",
                    "confirm",
                    size,
                    "下载和桌面常包含旧安装包、压缩包、视频和临时资料。",
                    "这些文件还需要吗？需要的话是否可以移动到其他盘归档？",
                    "生成候选清单，由用户选择删除或迁移。",
                    [path],
                    rollback="迁移可移动回原位置；删除前应进入回收站或先备份。",
                ))
            elif path_contains(path, "huggingface", "ollama", "comfyui", "stable-diffusion", "models") and size > 1:
                actions.append(make_action(
                    f"{drive}-model-review-{slug(path)}",
                    "整理 AI 模型文件",
                    "recommended",
                    "confirm",
                    size,
                    "模型文件通常很大，适合迁移或删除不用的版本。",
                    "这些模型是否还需要？是否可以迁移到其他盘？",
                    "生成模型文件清单，让用户选择保留、删除或迁移。",
                    [path],
                    rollback="删除模型通常可重新下载；迁移需更新应用配置。",
                ))

        for c in cats:
            label = (c.get("display") or c.get("name") or "").lower()
            if "inaccessible" in label:
                questions.append({
                    "id": f"{drive}-inaccessible-explain",
                    "question": f"{drive} 盘存在 {c.get('size_gb')} GB 无法细分的受保护占用；是否愿意以管理员方式复扫以获得更准确结果？",
                    "why": "受保护系统目录无法直接归因时，管理员复扫比猜测删除更可靠。",
                })

    deduped = dedupe_actions(actions)
    return {
        "source": str(source),
        "summary": {
            "drive_count": len(drives),
            "tight_drives": tight_drives,
            "roomy_drives": roomy_drives,
            "estimated_safe_gb": sum(a["estimated_gb"] for a in deduped if a["bucket"] == "safe"),
            "estimated_recommended_gb": sum(a["estimated_gb"] for a in deduped if a["bucket"] == "recommended"),
            "estimated_archive_gb": sum(a["estimated_gb"] for a in deduped if a["bucket"] == "archive"),
            "estimated_deep_gb": sum(a["estimated_gb"] for a in deduped if a["bucket"] == "deep"),
        },
        "questions": questions,
        "actions": deduped,
        "buckets": {
            "safe": [a for a in deduped if a["bucket"] == "safe"],
            "recommended": [a for a in deduped if a["bucket"] == "recommended"],
            "archive": [a for a in deduped if a["bucket"] == "archive"],
            "deep": [a for a in deduped if a["bucket"] == "deep"],
        },
    }


def slug(text: str) -> str:
    keep = []
    for ch in str(text).lower():
        keep.append(ch if ch.isalnum() else "-")
    out = "".join(keep).strip("-")
    while "--" in out:
        out = out.replace("--", "-")
    return out[:64] or "item"


def dedupe_actions(actions: list[dict]) -> list[dict]:
    """去重：相同 bucket + 路径集合的动作只保留一个。
    如果 inject_recommendations 和 large_files 扫描生成了相同目标的动作，
    保留 estimated_gb 更大的那个。"""
    seen = {}
    for action in actions:
        key = (tuple(sorted(action.get("paths") or [])), action["bucket"])
        if key not in seen:
            seen[key] = action
        else:
            # 保留估算更大的
            if action["estimated_gb"] > seen[key]["estimated_gb"]:
                seen[key] = action
    result = list(seen.values())
    return sorted(result, key=lambda a: ({"safe": 0, "recommended": 1, "archive": 2, "deep": 3}.get(a["bucket"], 9), -a["estimated_gb"]))


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Windows disk cleanup decision plan")
    parser.add_argument("scan_json", help="all_drives_scan.json or scan_data.json")
    parser.add_argument("--output", "-o", default="cleanup_plan.json")
    args = parser.parse_args()

    source = Path(args.scan_json)
    data = load_json(source)
    plan = build_plan(data, source)
    out = Path(args.output)
    out.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Cleanup plan generated: {out.resolve()}")


if __name__ == "__main__":
    main()
