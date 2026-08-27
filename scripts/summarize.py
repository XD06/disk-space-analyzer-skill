"""summarize.py — 从 scan_data.json 一键打印人类可读结论

agent 不再需要手写解析脚本：跑完扫描后直接执行本命令，把输出转述给用户即可。
内容：盘概况、完整对账表（加起来刚好等于实际已用）、"其中"透视、
Top 目录/文件、四桶建议汇总（若同目录存在 cleanup_plan.json）。

用法：
  python summarize.py <scan_data.json>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def load_json(path: str) -> dict:
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def gb(v) -> float:
    try:
        return round(float(v), 1)
    except (TypeError, ValueError):
        return 0.0


def bar(pct: float, width: int = 24) -> str:
    filled = int(round(pct / 100 * width))
    return "█" * filled + "░" * (width - filled)


def main() -> None:
    if len(sys.argv) < 2:
        print("用法: python summarize.py <scan_data.json>")
        sys.exit(1)

    data = load_json(sys.argv[1])
    src = Path(sys.argv[1]).resolve().parent

    meta = data.get("meta", {})
    di = data.get("drive_info", {})
    rec = data.get("reconciliation", {})
    drive = meta.get("drive", "?")

    print(f"═" * 62)
    print(f" {drive}: 盘占用分析 · {meta.get('scan_time', '')}")
    print(f" 扫描器 {meta.get('scanner', '?')} · {meta.get('duration_sec', '?')}s · "
          f"{meta.get('total_files', 0):,} 文件 / {meta.get('total_dirs', 0):,} 目录"
          f"（全深度，无层数限制）")
    print(f"═" * 62)
    print(f" 总容量 {di.get('total_gb', 0):>8.1f} GB")
    print(f" 已使用 {di.get('used_gb', 0):>8.1f} GB ({di.get('pct_used', 0)}%)  "
          f"{bar(di.get('pct_used', 0))}")
    print(f" 剩余   {di.get('free_gb', 0):>8.1f} GB")

    # ── 完整对账表：加起来刚好等于实际已用 ──
    print()
    print("─" * 62)
    print(" 已用容量完整构成（各项之和 = 实际已用）")
    print("─" * 62)
    total = 0.0
    for row in rec.get("rows", []):
        size = gb(row.get("size_gb"))
        total += size
        mark = "  " if row.get("kind") == "category" else "± "
        print(f" {mark}{row.get('label', ''):<34s} {size:>7.1f} GB "
              f"({row.get('pct', 0)}%)")
    if rec.get("shadow_storage_gb"):
        print(f"     └ 已测得其中系统还原点(卷影): {rec['shadow_storage_gb']} GB")
    print(f" {'合计':<36s} {total:>7.1f} GB  "
          f"{'✓ 对账一致' if rec.get('sum_check') == 'ok' else '⚠ 对账有偏差'}")
    if rec.get("denied_count"):
        print(f" （{rec['denied_count']} 个目录无权限访问，含系统还原点；"
              f"管理员权限复扫可细分）")

    # ── 其中透视 ──
    notable = data.get("notable") or []
    if notable:
        print()
        print("─" * 62)
        print(" 交叉透视（跨目录的决策要点）")
        print("─" * 62)
        for n in notable[:8]:
            print(f"   {n.get('name', ''):<30s} {gb(n.get('size_gb')):>7.1f} GB"
                  f"  ({n.get('count', 0)} 处) {n.get('note', '')}")

    # ── Top 目录 ──
    largest = (data.get("largest_dirs") or [])[:12]
    if largest:
        print()
        print("─" * 62)
        print(" 最大的 12 个目录（任意深度）")
        print("─" * 62)
        for d in largest:
            print(f"   {gb(d.get('size_gb')):>7.1f} GB  {d.get('path', '')}")

    # ── Top 大文件 ──
    files = (data.get("large_files") or [])[:8]
    if files:
        print()
        print("─" * 62)
        print(" 最大的 8 个文件")
        print("─" * 62)
        for f in files:
            print(f"   {gb(f.get('size_gb')):>7.1f} GB  {f.get('path', '')}")

    # ── 四桶建议汇总 ──
    plan_path = src / "cleanup_plan.json"
    if plan_path.exists():
        try:
            plan = load_json(str(plan_path))
            s = plan.get("summary", {})
            print()
            print("─" * 62)
            print(" 管理建议（详见 cleanup_plan.json）")
            print("─" * 62)
            print(f"   保守清理(安全):   ~{gb(s.get('estimated_safe_gb'))} GB")
            print(f"   迁移优化(需确认): ~{gb(s.get('estimated_recommended_gb'))} GB")
            print(f"   归档重整(需确认): ~{gb(s.get('estimated_archive_gb'))} GB")
            print(f"   深度整理(系统级): ~{gb(s.get('estimated_deep_gb'))} GB")
            for q in (plan.get("questions") or [])[:3]:
                print(f"   ❓ {q.get('question', '')}")
        except Exception:
            pass

    print()
    print("=== SUMMARY COMPLETE ===")


if __name__ == "__main__":
    main()
