"""build_report.py — 将 scan_data.json 注入 HTML 模板生成报告

用法:
  python build_report.py scan_data.json                    # 输出到当前目录
  python build_report.py scan_data.json --output report.html
  python build_report.py scan_data.json --output report.html --open

依赖: 仅 Python 标准库
"""

import json
import subprocess
import sys
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent


def load_json(path: str) -> dict:
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def build_report_data(raw: dict) -> dict:
    """将原始 scan_data 转换为模板需要的结构。"""
    di = raw.get("drive_info", {})
    cleanup = raw.get("cleanup_summary") or _load_cleanup_summary(raw)
    tree = raw.get("tree") or raw.get("tree_data") or []
    categories = raw.get("categories") or _auto_categories(tree, di)
    flattened = raw.get("flattened") or _flatten_tree(tree)
    large_files = raw.get("large_files") or []
    reco = raw.get("recommendations") or raw.get("recommendation_slots") or {}

    top_dirs = _build_top_dirs(flattened, tree, 20)
    if raw.get("largest_dirs"):
        # 新扫描器提供任意深度最大目录，优先使用
        top_dirs = []
        for d in raw["largest_dirs"][:20]:
            d = dict(d)
            d["rank"] = len(top_dirs) + 1
            d["short_name"] = _short_name(d.get("path", ""))
            d["type_label"], d["action_hint"], d["risk"] = _classify_path(d.get("path", ""))
            top_dirs.append(d)

    return {
        "meta": raw.get("meta", {}),
        "drive_info": di,
        "reconciliation": raw.get("reconciliation"),
        "notable": raw.get("notable"),
        "categories": categories,
        "topDirs": top_dirs,
        "flattened": flattened[:30],
        "large_files": large_files[:20],
        "treemap": _build_treemap(categories),
        "tree": tree,
        "recommendations": reco,
        "action_summary": _build_action_summary(reco, cleanup),
        "cleanup_summary": cleanup,
        "category_notes": _build_category_notes(categories),
    }


def _flatten_tree(nodes, depth=0, parent="") -> list:
    """递归打平树结构为扁平列表。"""
    result = []
    for n in nodes:
        path = n.get("path") or n.get("name") or n.get("p", "")
        size = n.get("size_gb") or n.get("s", 0)
        pct = n.get("pct") or n.get("pc", 0)
        entry = {"path": path, "size_gb": round(size, 2), "depth": depth,
                 "parent": parent, "pct": round(pct, 1)}
        result.append(entry)
        kids = n.get("children") or n.get("kids") or []
        if kids:
            result.extend(_flatten_tree(kids, depth + 1, path))
    return result


def _build_top_dirs(flattened, tree, n=20):
    """从扁平列表或树中提取 Top N 目录。"""
    if not flattened:
        return []
    sorted_dirs = sorted(
        [d for d in flattened if d["depth"] > 0],
        key=lambda x: x["size_gb"], reverse=True
    )[:n]
    for i, d in enumerate(sorted_dirs, 1):
        d["rank"] = i
        d["short_name"] = _short_name(d.get("path", ""))
        d["type_label"], d["action_hint"], d["risk"] = _classify_path(d.get("path", ""))
    return sorted_dirs


def _short_name(path: str) -> str:
    """生成更适合图表展示的短名称。"""
    parts = [p for p in path.replace("/", "\\").split("\\") if p]
    if not parts:
        return path
    name = parts[-1]
    if name.startswith("{") and len(name) > 18:
        return name[:8] + "..." + name[-4:]
    if name.lower().startswith("nvlt.inf_"):
        return "NVIDIA driver package"
    if name.lower().startswith("amd64_"):
        return "Windows component"
    return name if len(name) <= 28 else name[:24] + "..."


def _classify_path(path: str) -> tuple[str, str, str]:
    p = path.lower()
    if "\\windows\\winsxs" in p:
        return "Windows Component Store", "系统维护，不手动删除", "system"
    if "\\windows\\system32" in p:
        return "Windows System32", "系统目录，不手动删除", "system"
    if "\\windows\\system32\\driverstore" in p or "\\driverstore" in p:
        return "Driver Store", "驱动缓存，谨慎处理", "caution"
    if "\\users\\" in p and "\\appdata\\" in p:
        return "User AppData", "看应用类型决定", "review"
    if "\\users\\" in p:
        return "User Data", "按需整理", "review"
    if "\\program files" in p:
        return "Application", "应用目录，不直接删除", "review"
    if "\\wsl" in p or p.endswith(".vhdx"):
        return "WSL", "可考虑压缩，不删除", "caution"
    if "\\filehistory" in p:
        return "File History", "备份数据，先确认", "caution"
    if "\\temp" in p or "\\cache" in p:
        return "Cache/Temp", "通常可清理", "safe"
    return "Folder", "仅作定位参考", "review"


def _build_action_summary(reco: dict, cleanup: dict | None) -> dict:
    safe = reco.get("safe") or []
    recommended = reco.get("recommended") or []
    deep = reco.get("deep") or []
    safe_total = round(sum(float(i.get("size_gb") or i.get("potential_gb") or 0) for i in safe), 2)
    recommended_total = round(sum(float(i.get("size_gb") or i.get("potential_gb") or 0) for i in recommended), 2)
    deep_total = round(sum(float(i.get("size_gb") or i.get("potential_gb") or 0) for i in deep), 2)
    cleaned = 0
    before = after = None
    if cleanup:
        cleaned = float(cleanup.get("freed_gb") or cleanup.get("total_freed_gb") or 0)
        before = cleanup.get("before_gb") or cleanup.get("BeforeGB")
        after = cleanup.get("after_gb") or cleanup.get("AfterGB") or cleanup.get("free_gb")
    return {
        "safe_total_gb": safe_total,
        "recommended_total_gb": recommended_total,
        "deep_total_gb": deep_total,
        "cleaned_gb": round(cleaned, 2),
        "before_free_gb": before,
        "after_free_gb": after,
        "next_best_action": _next_best_action(safe, recommended, deep),
    }


def _next_best_action(safe, caution, system) -> str:
    if safe:
        return f"先处理 {safe[0].get('name', '安全清理项')}"
    if caution:
        return f"确认后再处理 {caution[0].get('name', '需确认项')}"
    if system:
        return f"仅在理解影响后优化 {system[0].get('name', '系统项')}"
    return "当前没有明显的自动清理建议"


def _build_category_notes(categories: list[dict]) -> dict:
    notes = {}
    for c in categories:
        label = c.get("display") or c.get("name") or ""
        key = label.lower()
        if "inaccessible" in key:
            notes[label] = "受权限限制无法继续展开的系统占用。通常包含受保护目录、系统还原、虚拟内存或扫描器无法访问的位置；不建议直接删除。"
        elif "system hidden" in key:
            notes[label] = "隐藏系统文件，例如 pagefile.sys、hiberfil.sys 或受保护文件。只能通过系统设置优化。"
        elif "windows" in key:
            notes[label] = "Windows 系统目录。不要手动删除其中内容，可使用系统清理工具。"
        elif "wsl" in key:
            notes[label] = "WSL 虚拟磁盘。可通过压缩回收空洞空间，不应直接删除 vhdx。"
    return notes


def _load_cleanup_summary(raw: dict) -> dict | None:
    """从 scan_data 同目录加载清理日志，存在则用于前后对比。"""
    meta = raw.get("meta", {})
    scan_path = meta.get("source_json") or raw.get("_source_json")
    candidates = []
    if scan_path:
        base = Path(scan_path).resolve().parent
        candidates.extend([
            base / "cleanup_log_latest.json",       # 新执行器写的最新真实执行
            base / "safe_cleanup_log.json",         # 旧格式
            base / "browser_cache_cleanup_log.json",
        ])
    for cand in candidates:
        if cand.exists():
            try:
                with cand.open(encoding="utf-8-sig") as f:
                    log = json.load(f)
                before = None
                after = log.get("free_gb")
                freed = 0
                for item in log.get("results", []):
                    freed += float(item.get("freed_gb") or 0)
                    before = before or item.get("free_before_gb")
                    after = item.get("free_after_gb") or after
                if (not freed) and before and after:
                    freed = max(0, float(after) - float(before))
                return {
                    "cleanup_time": log.get("cleanup_time") or log.get("CleanupTime"),
                    "before_gb": before,
                    "after_gb": after,
                    "freed_gb": round(freed, 2),
                }
            except Exception:
                pass
    return None


def _build_treemap(categories):
    """从 categories 生成 treemap 需要的格式。"""
    colors = ["#4f56d9", "#3b82f6", "#f59e0b", "#dc2626",
              "#0891b2", "#7c3aed", "#6b7280", "#929aab"]
    return [
        {"name": c.get("display") or c["name"],
         "size": round(c["size_gb"], 1),
         "color": colors[i % len(colors)]}
        for i, c in enumerate(categories) if c["size_gb"] > 0.5
    ]


def _auto_categories(tree, drive_info):
    """当 scan_disk.ps1 未提供 categories 时，从树结构自动归类。"""
    if not tree:
        return [{"name": "系统文件", "display": "系统文件",
                 "size_gb": round(drive_info.get("used_gb", 0), 1), "pct": 100}]
    known = {
        "Users": "用户数据", "Windows": "Windows 系统",
        "Program Files": "应用程序", "Program Files (x86)": "应用程序",
        "ProgramData": "系统数据",
    }
    cats = {}
    other = 0
    for n in tree:
        name = n.get("path") or n.get("name") or n.get("p", "")
        size = n.get("size_gb") or n.get("s", 0)
        display = known.get(name, "其他")
        if display == "其他":
            other += size
            continue
        cats.setdefault(display, 0)
        cats[display] += size
    if other > 0:
        cats["其他"] = other
    total = sum(cats.values()) or 1
    return [
        {"name": k, "display": k, "size_gb": round(v, 1),
         "pct": round(v / total * 100, 1)}
        for k, v in sorted(cats.items(), key=lambda x: -x[1])
    ]


def inject(template_path: Path, data: dict, drive_letter: str, scan_time: str,
           inline_assets: bool = True) -> str:
    """将数据注入 HTML 模板，返回完整 HTML。

    inline_assets=True 时把 Chart.js 和 treemap 插件直接内联进 HTML，
    这样生成的静态 report.html 双击即可打开（不依赖 server.py 的资源路由）。
    """
    html = template_path.read_text(encoding="utf-8")
    replacements = {
        "{{DATA_JSON}}": json.dumps(data, ensure_ascii=False, default=str),
        "{{DRIVE_LETTER}}": drive_letter.upper(),
        "{{SCAN_TIME}}": scan_time,
    }
    for placeholder, value in replacements.items():
        html = html.replace(placeholder, value)

    if inline_assets:
        assets_dir = SCRIPT_DIR.parent / "assets"
        for src_tag, asset_name in (
            ('<script src="/chart.umd.min.js"></script>', "chart.umd.min.js"),
            ('<script src="/treemap.js"></script>', "chartjs-chart-treemap.min.js"),
        ):
            asset_path = assets_dir / asset_name
            if src_tag in html and asset_path.exists():
                content = asset_path.read_text(encoding="utf-8")
                html = html.replace(src_tag, f"<script>{content}</script>")
    return html


def main():
    import argparse
    parser = argparse.ArgumentParser(description="磁盘扫描报告生成器")
    parser.add_argument("json_path", help="scan_data.json 路径")
    parser.add_argument("--output", "-o", default="report.html", help="输出 HTML 路径")
    parser.add_argument("--open", action="store_true", help="生成后自动打开浏览器")
    parser.add_argument("--template", default=None,
                        help="HTML 模板路径（默认与脚本同目录下的 report_template.html）")
    args = parser.parse_args()

    raw = load_json(args.json_path)
    raw.setdefault("_source_json", str(Path(args.json_path).resolve()))
    report_data = build_report_data(raw)

    meta = raw.get("meta", {})
    drive = meta.get("drive", "C")
    scan_time = meta.get("scan_time", "")

    template_path = Path(args.template) if args.template else SCRIPT_DIR / "report_template.html"
    if not template_path.exists():
        print(f"错误: 模板不存在 {template_path}")
        sys.exit(1)

    html = inject(template_path, report_data, drive, scan_time)
    output_path = Path(args.output)
    output_path.write_text(html, encoding="utf-8")
    print(f"报告已生成: {output_path.resolve()}")

    if args.open:
        subprocess.run(["cmd", "/c", "start", "", str(output_path.resolve())],
                       shell=True)


if __name__ == "__main__":
    main()
