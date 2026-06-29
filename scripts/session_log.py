"""session_log.py — 统一会话日志，贯穿扫描→清理→迁移→归档全流程

设计目标：
  - 用户透明：每个阶段都有人类可读的摘要
  - 审计追踪：所有操作记录到单个 session_log.json，可追溯
  - 交互确认：删除/迁移前强制展示将要执行的操作，等待用户确认

用法（被其他脚本 import）:
  from session_log import SessionLogger

  logger = SessionLogger(output_dir)
  logger.log_scan(drives_summary)
  logger.log_cleanup_start(actions)
  logger.log_cleanup_result(results)
  logger.log_migration_start(actions)
  logger.log_migration_result(results)
  logger.save()

  # 交互确认
  confirmed = logger.confirm_actions(actions, action_type="删除")
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any


class SessionLogger:
    """贯穿整个磁盘管理会话的统一日志。"""

    def __init__(self, output_dir: str | Path):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = self.output_dir / "session_log.json"
        self.session_start = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.entries: list[dict] = []
        # 尝试加载已有会话日志（追加模式）
        if self.log_path.exists():
            try:
                existing = json.loads(self.log_path.read_text(encoding="utf-8-sig"))
                self.entries = existing.get("entries", [])
            except Exception:
                pass

    def _add_entry(self, phase: str, event: str, data: dict) -> None:
        entry = {
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "phase": phase,
            "event": event,
            "data": data,
        }
        self.entries.append(entry)

    # ─── 扫描阶段 ─────────────────────────────────────────

    def log_scan(self, drives: list[dict]) -> None:
        """记录扫描结果摘要。"""
        self._add_entry("scan", "scan_complete", {
            "drive_count": len(drives),
            "drives": [
                {
                    "drive": d.get("drive", "?"),
                    "total_gb": d.get("total_gb", 0),
                    "used_gb": d.get("used_gb", 0),
                    "free_gb": d.get("free_gb", 0),
                    "pct_used": d.get("pct_used", 0),
                    "status": d.get("status", "ok"),
                }
                for d in drives
            ],
        })

    def print_scan_summary(self, drives: list[dict]) -> None:
        """打印人类可读的扫描摘要 — 必须让用户知道扫描到了什么。"""
        print("\n" + "=" * 60)
        print("扫描结果摘要")
        print("=" * 60)
        for d in drives:
            letter = d.get("drive", "?")
            total = d.get("total_gb", 0)
            used = d.get("used_gb", 0)
            free = d.get("free_gb", 0)
            pct = d.get("pct_used", 0)
            status = d.get("status", "ok")
            label = d.get("label", "")

            status_icon = {"critical": "[!]", "tight": "[~]", "ok": "[OK]"}.get(status, "[?]")
            bar_filled = int(pct / 10)
            bar = "#" * bar_filled + "." * (10 - bar_filled)

            print(f"\n  {status_icon} {letter}: {label}")
            print(f"     [{bar}] {pct:.0f}% 已用")
            print(f"     总量 {total:.1f} GB | 已用 {used:.1f} GB | 可用 {free:.1f} GB")

            if status == "critical":
                print(f"     >>> 空间严重不足！建议立即清理或迁移 <<<")
            elif status == "tight":
                print(f"     >>> 空间偏紧，建议关注 <<<")

        # 紧张盘和宽裕盘
        tight = [d["drive"] for d in drives if d.get("status") in ("critical", "tight")]
        roomy = [d["drive"] for d in drives if d.get("free_gb", 0) > 50 and d.get("pct_used", 0) < 80]
        if tight and roomy:
            print(f"\n  空间紧张: {', '.join(f'{d}:' for d in tight)}")
            print(f"  空间宽裕: {', '.join(f'{d}:' for d in roomy)}")
            print(f"  >>> 可考虑将数据从紧张盘迁移到宽裕盘 <<<")
        print("=" * 60)

    # ─── 清理阶段 ─────────────────────────────────────────

    def log_cleanup_start(self, actions: list[dict]) -> None:
        """记录清理操作开始（用户确认后）。"""
        self._add_entry("cleanup", "cleanup_start", {
            "action_count": len(actions),
            "actions": [
                {
                    "id": a.get("id", ""),
                    "title": a.get("title", ""),
                    "bucket": a.get("bucket", ""),
                    "estimated_gb": a.get("estimated_gb", 0),
                    "paths": a.get("paths", []),
                }
                for a in actions
            ],
        })

    def log_cleanup_result(self, results: list[dict]) -> None:
        """记录清理操作结果。"""
        total_freed = sum(r.get("freed_gb", 0) for r in results)
        total_removed = sum(r.get("removed_items", 0) for r in results)
        self._add_entry("cleanup", "cleanup_complete", {
            "total_freed_gb": round(total_freed, 2),
            "total_removed_items": total_removed,
            "result_count": len(results),
            "results": results,
        })

    def print_cleanup_summary(self, results: list[dict]) -> None:
        """打印人类可读的清理结果摘要。"""
        print("\n" + "=" * 60)
        print("清理结果")
        print("=" * 60)
        total_freed = 0.0
        total_removed = 0
        for r in results:
            name = r.get("name", "")
            status = r.get("status", "unknown")
            freed = r.get("freed_gb", 0)
            removed = r.get("removed_items", 0)
            skipped = r.get("skipped_items", 0)
            total_freed += freed
            total_removed += removed

            if status == "executed":
                print(f"\n  [OK] {name}")
                print(f"       释放 {freed:.2f} GB | 删除 {removed} 项 | 跳过 {skipped} 项")
                before = r.get("free_before_gb", 0)
                after = r.get("free_after_gb", 0)
                print(f"       磁盘空间: {before:.1f} -> {after:.1f} GB")
            elif status == "skipped":
                print(f"\n  [SKIP] {name}")
                for err in r.get("errors", [])[:2]:
                    print(f"       {err}")
            elif status == "partial":
                print(f"\n  [PARTIAL] {name}")
                print(f"       释放 {freed:.2f} GB | 删除 {removed} 项")
                for err in r.get("errors", [])[:2]:
                    print(f"       [WARN] {err}")

        print(f"\n  {'─' * 40}")
        print(f"  总计释放: {total_freed:.2f} GB")
        print(f"  总计删除: {total_removed} 项")
        print("=" * 60)

    # ─── 迁移阶段 ─────────────────────────────────────────

    def log_migration_start(self, actions: list[dict], target_drive: str) -> None:
        """记录迁移操作开始。"""
        self._add_entry("migration", "migration_start", {
            "target_drive": target_drive,
            "action_count": len(actions),
            "actions": [
                {
                    "id": a.get("id", ""),
                    "title": a.get("title", ""),
                    "bucket": a.get("bucket", ""),
                    "estimated_gb": a.get("estimated_gb", 0),
                    "paths": a.get("paths", []),
                }
                for a in actions
            ],
        })

    def log_migration_result(self, results: list[dict]) -> None:
        """记录迁移操作结果。"""
        total_moved = sum(
            r.get("moved_size_gb", r.get("original_size_gb", 0))
            for r in results
            if r.get("status") in ("migrated", "moved", "moved_with_symlink",
                                    "archived", "archived_and_deleted", "partial")
        )
        manual_count = sum(1 for r in results if r.get("status") == "manual_guide")
        self._add_entry("migration", "migration_complete", {
            "total_moved_gb": round(total_moved, 2),
            "manual_guide_count": manual_count,
            "result_count": len(results),
            "results": results,
        })

    def print_migration_summary(self, results: list[dict]) -> None:
        """打印人类可读的迁移结果摘要。"""
        print("\n" + "=" * 60)
        print("迁移结果")
        print("=" * 60)
        total_moved = 0.0
        manual_guides = 0

        for r in results:
            name = r.get("name", "")
            status = r.get("status", "unknown")

            if status == "manual_guide":
                app_name = r.get("app_name", "")
                manual_guides += 1
                print(f"\n  [MANUAL] {name}")
                print(f"           需在 {app_name} 应用内操作:")
                for line in r.get("guide", "").split("\n"):
                    print(f"           {line}")

            elif status in ("migrated", "moved", "moved_with_symlink"):
                moved_gb = r.get("moved_size_gb", 0)
                total_moved += moved_gb
                source = r.get("source", r.get("source_path", ""))
                target = r.get("target", r.get("target_path", ""))
                print(f"\n  [OK] {name}")
                print(f"       迁移 {moved_gb:.2f} GB")
                print(f"       从: {source}")
                print(f"       到: {target}")
                if r.get("symlink_created"):
                    print(f"       [OK] 已创建符号链接（原路径仍可访问）")
                sfb = r.get("source_free_before_gb", 0)
                sfa = r.get("source_free_after_gb", 0)
                tfb = r.get("target_free_before_gb", 0)
                tfa = r.get("target_free_after_gb", 0)
                print(f"       源盘空间: {sfb:.1f} -> {sfa:.1f} GB (+{max(0, sfa-sfb):.1f})")
                print(f"       目标盘空间: {tfb:.1f} -> {tfa:.1f} GB (-{max(0, tfb-tfa):.1f})")

            elif status in ("archived", "archived_and_deleted"):
                orig_gb = r.get("original_size_gb", 0)
                arch_gb = r.get("archive_size_gb", 0)
                ratio = r.get("compression_ratio", 0)
                total_moved += orig_gb
                print(f"\n  [ARCHIVED] {name}")
                print(f"       原始 {orig_gb:.2f} GB -> 压缩 {arch_gb:.2f} GB (节省 {ratio:.0%})")
                if r.get("original_deleted"):
                    print(f"       [OK] 原目录已删除")
                else:
                    print(f"       [INFO] 原目录保留")

            elif status == "skipped":
                print(f"\n  [SKIP] {name}")
                for err in r.get("errors", [])[:2]:
                    print(f"       {err}")

            elif status == "failed":
                print(f"\n  [FAIL] {name}")
                for err in r.get("errors", [])[:2]:
                    print(f"       {err}")

            elif status == "dry_run":
                source = r.get("source", r.get("source_path", ""))
                target = r.get("target", r.get("target_path", ""))
                print(f"\n  [DRY RUN] {name}")
                print(f"       从: {source}")
                print(f"       到: {target}")

        print(f"\n  {'─' * 40}")
        print(f"  总计迁移: {total_moved:.2f} GB")
        if manual_guides:
            print(f"  需手动操作: {manual_guides} 项")
        print("=" * 60)

    # ─── 交互确认 ─────────────────────────────────────────

    def confirm_actions(
        self,
        actions: list[dict],
        action_type: str = "操作",
        show_paths: bool = True,
    ) -> bool:
        """向用户展示将要执行的操作并请求确认。

        Args:
            actions: 要执行的操作列表
            action_type: 操作类型描述（如"删除"、"迁移"、"归档"）
            show_paths: 是否显示具体路径

        Returns:
            True 如果用户确认
        """
        print("\n" + "=" * 60)
        print(f"即将执行以下 {action_type}操作（共 {len(actions)} 项）")
        print("=" * 60)

        total_gb = 0
        for i, action in enumerate(actions, 1):
            title = action.get("title", action.get("name", ""))
            est = action.get("estimated_gb", action.get("size_gb", 0))
            total_gb += est if isinstance(est, (int, float)) else 0
            bucket = action.get("bucket", "")

            print(f"\n  [{i}] {title}")
            if est:
                print(f"      预估: {est} GB")
            if bucket:
                print(f"      级别: {bucket}")
            if show_paths:
                paths = action.get("paths", [])
                for p in paths[:3]:
                    print(f"      路径: {p}")
                if len(paths) > 3:
                    print(f"      ... 还有 {len(paths) - 3} 个路径")

            # 如果有需要关闭的应用
            requires = action.get("requires_app_closed", [])
            if requires:
                print(f"      [!] 需先关闭: {', '.join(requires)}")

            # 如果有回滚说明
            rollback = action.get("rollback", "")
            if rollback:
                print(f"      回滚: {rollback}")

        print(f"\n  {'─' * 40}")
        print(f"  总计预估影响: {total_gb:.2f} GB")

        # 提示用户
        print("\n" + "-" * 60)
        print("请确认:")
        print("  输入 yes 确认执行")
        print("  输入 no  取消")
        print("  输入 dry 切换为 dry-run 模式（预览不执行）")
        print("-" * 60)

        try:
            choice = input(">>> ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("\n已取消")
            return False

        if choice in ("yes", "y", "确认"):
            self._add_entry("user_confirm", "confirmed", {
                "action_type": action_type,
                "action_count": len(actions),
                "total_estimated_gb": round(total_gb, 2),
            })
            return True
        elif choice == "dry":
            self._add_entry("user_confirm", "dry_run_requested", {
                "action_type": action_type,
                "action_count": len(actions),
            })
            return "dry"
        else:
            self._add_entry("user_confirm", "cancelled", {
                "action_type": action_type,
                "action_count": len(actions),
            })
            print("已取消")
            return False

    def notify(self, message: str, level: str = "info") -> None:
        """通用通知 — 记录并打印。"""
        icons = {"info": "[INFO]", "warn": "[WARN]", "error": "[ERROR]", "ok": "[OK]"}
        icon = icons.get(level, "[INFO]")
        print(f"  {icon} {message}")
        self._add_entry("notify", level, {"message": message})

    # ─── 保存 ─────────────────────────────────────────────

    def save(self) -> None:
        """保存会话日志。"""
        log = {
            "session_start": self.session_start,
            "session_end": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "entry_count": len(self.entries),
            "entries": self.entries,
        }
        self.log_path.write_text(
            json.dumps(log, ensure_ascii=False, indent=2),
            encoding="utf-8"
        )

    def print_session_summary(self) -> None:
        """打印整个会话的最终摘要。"""
        print("\n" + "=" * 60)
        print("会话总结")
        print("=" * 60)

        # 统计各阶段
        phases = {}
        for entry in self.entries:
            phase = entry.get("phase", "unknown")
            if phase not in phases:
                phases[phase] = []
            phases[phase].append(entry)

        for phase, entries in phases.items():
            print(f"\n  [{phase}]")
            for entry in entries:
                event = entry.get("event", "")
                ts = entry.get("timestamp", "")
                data = entry.get("data", {})

                if event == "scan_complete":
                    drive_count = data.get("drive_count", 0)
                    print(f"    {ts} - 扫描完成 ({drive_count} 个驱动器)")
                elif event == "cleanup_start":
                    count = data.get("action_count", 0)
                    print(f"    {ts} - 开始清理 ({count} 个操作)")
                elif event == "cleanup_complete":
                    freed = data.get("total_freed_gb", 0)
                    removed = data.get("total_removed_items", 0)
                    print(f"    {ts} - 清理完成 (释放 {freed:.2f} GB, 删除 {removed} 项)")
                elif event == "migration_start":
                    count = data.get("action_count", 0)
                    target = data.get("target_drive", "?")
                    print(f"    {ts} - 开始迁移 ({count} 个操作 -> {target}:)")
                elif event == "migration_complete":
                    moved = data.get("total_moved_gb", 0)
                    manual = data.get("manual_guide_count", 0)
                    print(f"    {ts} - 迁移完成 (迁移 {moved:.2f} GB, 手动 {manual} 项)")
                elif event == "confirmed":
                    action_type = data.get("action_type", "")
                    print(f"    {ts} - 用户确认 {action_type}")
                elif event == "cancelled":
                    action_type = data.get("action_type", "")
                    print(f"    {ts} - 用户取消 {action_type}")

        print(f"\n  会话日志: {self.log_path}")
        print("=" * 60)
