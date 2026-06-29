"""build_multi_report.py — 多盘对比 HTML 报告生成器

从 all_drives_scan.json 生成多盘对比视图报告。
包含：磁盘压力分析、每盘分类饼图、清理建议汇总、跨盘迁移建议。
自包含单文件 HTML，使用 Chart.js CDN。

用法:
  python build_multi_report.py all_drives_scan.json --output multi_report.html
  python build_multi_report.py all_drives_scan.json --output multi_report.html --open
"""

import argparse
import json
import subprocess
from datetime import datetime
from pathlib import Path


# ─── 颜色方案 ──────────────────────────────────────────────
CATEGORY_COLORS = {
    "System Hidden": "#6366f1",
    "Windows System": "#3b82f6",
    "WSL": "#8b5cf6",
    "Applications": "#06b6d4",
    "User Data": "#10b981",
    "System Data": "#f59e0b",
    "Inaccessible System": "#94a3b8",
    "Other": "#ec4899",
}
DEFAULT_COLOR = "#6b7280"

BUCKET_COLORS = {"safe": "#10b981", "recommended": "#f59e0b", "archive": "#8b5cf6", "deep": "#6366f1"}
BUCKET_LABELS = {"safe": "保守清理", "recommended": "迁移优化", "archive": "归档重整", "deep": "深度整理"}


def load_json(path: str) -> dict:
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def status_color(status: str) -> str:
    return {"critical": "#dc2626", "tight": "#d97706", "ok": "#10b981"}.get(status, "#6b7280")


def status_label(status: str) -> str:
    return {"critical": "危险", "tight": "紧张", "ok": "正常"}.get(status, status)


def esc(s: str) -> str:
    """HTML 转义。"""
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def get_cat_color(name: str) -> str:
    return CATEGORY_COLORS.get(name, DEFAULT_COLOR)


def try_load_scan_data(scan_json: str, base_dir: Path) -> dict:
    """尝试加载子盘 scan_data.json，多路径回退。"""
    p = Path(scan_json)
    if not p.is_absolute():
        candidates = [base_dir / p, p, base_dir.parent / p]
        for cand in candidates:
            if cand.exists():
                p = cand
                break
    if p.exists():
        try:
            return load_json(str(p))
        except Exception:
            pass
    return {}


def build_drive_cards(drives: list) -> str:
    cards = []
    for d in drives:
        status = d.get("status", "ok")
        color = status_color(status)
        total = d.get("total_gb", 0)
        used = d.get("used_gb", 0)
        free = d.get("free_gb", 0)
        pct = d.get("pct_used", 0)
        letter = d.get("drive", "?")
        label = d.get("label", "")
        bar_color = "#dc2626" if pct > 90 else "#d97706" if pct > 80 else "#10b981"
        cards.append(f"""
        <div class="drive-card-mini" style="border-left:4px solid {color}">
          <div class="drive-header">
            <span class="drive-letter">{letter}:</span>
            <span class="drive-label">{esc(label)}</span>
            <span class="status-badge" style="background:{color}1a;color:{color}">{status_label(status)}</span>
          </div>
          <div class="drive-stats">
            <div class="stat"><span class="stat-val">{total:.1f}</span><span class="stat-unit">GB 总量</span></div>
            <div class="stat"><span class="stat-val" style="color:#4f56d9">{used:.1f}</span><span class="stat-unit">GB 已用</span></div>
            <div class="stat"><span class="stat-val" style="color:#10b981">{free:.1f}</span><span class="stat-unit">GB 可用</span></div>
          </div>
          <div class="mini-bar-wrap">
            <div class="mini-bar"><div class="mini-bar-fill" style="width:{min(pct,100):.1f}%;background:{bar_color}"></div></div>
            <span class="mini-pct">{pct:.0f}%</span>
          </div>
        </div>""")
    return "\n".join(cards)


def build_category_charts_js(drives: list) -> str:
    """为每个盘生成一个分类饼图的 JS 代码。"""
    scripts = []
    for i, d in enumerate(drives):
        letter = d.get("drive", "?")
        cats = d.get("top_categories", []) or []
        labels = [c.get("display", c.get("name", "")) for c in cats]
        values = [c.get("size_gb", 0) for c in cats]
        colors = [get_cat_color(c.get("name", "")) for c in cats]
        labels_js = json.dumps(labels, ensure_ascii=False)
        values_js = json.dumps(values)
        colors_js = json.dumps(colors)
        scripts.append(f"""
    new Chart(document.getElementById('catChart{i}'), {{
      type: 'doughnut',
      data: {{ labels: {labels_js}, datasets: [{{ data: {values_js}, backgroundColor: {colors_js}, borderWidth: 2, borderColor: '#fff' }}] }},
      options: {{
        responsive: true, maintainAspectRatio: false, cutout: '62%',
        plugins: {{
          legend: {{ position: 'right', labels: {{ font: {{ size: 11 }}, boxWidth: 12, padding: 8 }} }},
          tooltip: {{ callbacks: {{ label: (ctx) => ` ${{ctx.label}}: ${{ctx.parsed}} GB` }} }}
        }}
      }}
    }});""")
    return "\n".join(scripts)


def build_category_section(drives: list) -> str:
    """每盘一个分类饼图。"""
    charts = []
    for i, d in enumerate(drives):
        letter = d.get("drive", "?")
        charts.append(f"""
      <div class="cat-chart-card">
        <h3>{letter}: 分类分布</h3>
        <div class="chart-wrap"><canvas id="catChart{i}"></canvas></div>
      </div>""")
    return "\n".join(charts)


def build_large_files_table(drives: list) -> str:
    rows = []
    for d in drives:
        letter = d.get("drive", "?")
        files = d.get("top_large_files", []) or []
        for f in files[:8]:
            path = f.get("path", "")
            short = path.split("\\")[-1] if "\\" in path else path
            size = f.get("size_gb", 0)
            cat = f.get("category", "")
            rows.append(
                f"<tr><td class='drive-col'>{letter}:</td>"
                f"<td title='{esc(path)}'>{esc(short)}</td>"
                f"<td class='size-text'>{size:.1f} GB</td>"
                f"<td><span class='cat-tag'>{esc(cat)}</span></td></tr>"
            )
    return "\n".join(rows)


def build_pressure_section(pressure: dict, drives: list) -> str:
    tight = pressure.get("tight_drives", []) or []
    roomy = pressure.get("roomy_drives", []) or []
    if not tight and not roomy:
        return ""
    tight_html = ", ".join(f"{d}:" for d in tight) or "无"
    roomy_html = ", ".join(f"{d}:" for d in roomy) or "无"
    hint = ""
    if tight and roomy:
        hint = f'<p class="pressure-hint">建议将 {tight_html} 盘的数据迁移到 {roomy_html} 盘</p>'
    return f"""
    <div class="pressure-card">
      <h2>磁盘压力分析</h2>
      <div class="pressure-grid">
        <div class="pressure-item" style="border-color:#dc2626">
          <div class="pressure-label" style="color:#dc2626">空间紧张</div>
          <div class="pressure-drives">{tight_html}</div>
        </div>
        <div class="pressure-item" style="border-color:#10b981">
          <div class="pressure-label" style="color:#10b981">空间宽裕</div>
          <div class="pressure-drives">{roomy_html}</div>
        </div>
      </div>
      {hint}
    </div>"""


def build_recommendations_section(drives: list, source: Path) -> str:
    """从每个子盘的 scan_data.json 读取建议，生成汇总。"""
    base_dir = source.parent
    all_recs = {"safe": [], "recommended": [], "archive": [], "deep": []}
    rec_by_drive = {}

    for d in drives:
        letter = d.get("drive", "?")
        scan_json = d.get("scan_json", "")
        scan_data = try_load_scan_data(scan_json, base_dir)
        recs = scan_data.get("recommendations", {})
        rec_by_drive[letter] = recs
        for bucket in ("safe", "recommended", "archive", "deep"):
            all_recs[bucket].extend(recs.get(bucket, []))

    # 汇总卡片
    summary_cards = []
    for bucket in ("safe", "recommended", "archive", "deep"):
        items = all_recs[bucket]
        total_gb = sum(r.get("size_gb", 0) for r in items)
        color = BUCKET_COLORS[bucket]
        label = BUCKET_LABELS[bucket]
        summary_cards.append(f"""
      <div class="rec-summary-card" style="border-top:3px solid {color}">
        <div class="rec-label" style="color:{color}">{label}</div>
        <div class="rec-count">{len(items)} 项</div>
        <div class="rec-size" style="color:{color}">{total_gb:.1f} GB</div>
      </div>""")

    # 每盘建议明细
    detail_rows = []
    for d in drives:
        letter = d.get("drive", "?")
        recs = rec_by_drive.get(letter, {})
        for bucket in ("safe", "recommended", "archive", "deep"):
            for r in recs.get(bucket, []):
                name = r.get("name", "")
                size = r.get("size_gb", 0)
                why = r.get("why", "")
                cmd = r.get("cmd", "")
                color = BUCKET_COLORS[bucket]
                label = BUCKET_LABELS[bucket]
                detail_rows.append(
                    f"<tr>"
                    f"<td class='drive-col'>{letter}:</td>"
                    f"<td><span class='bucket-tag' style='background:{color}1a;color:{color}'>{label}</span></td>"
                    f"<td class='rec-name'>{esc(name)}</td>"
                    f"<td class='size-text'>{size:.2f} GB</td>"
                    f"<td class='rec-why'>{esc(why[:80])}</td>"
                    f"</tr>"
                )

    detail_html = "\n".join(detail_rows) if detail_rows else "<tr><td colspan='5' style='text-align:center;color:#929aab;padding:24px'>无建议数据</td></tr>"

    return f"""
  <div class="card">
    <div class="card-header"><h2>清理建议汇总</h2></div>
    <div class="card-body">
      <div class="rec-summary-grid">
        {''.join(summary_cards)}
      </div>
      <table style="margin-top:16px">
        <thead><tr><th>盘符</th><th>级别</th><th>建议项</th><th>预估释放</th><th>说明</th></tr></thead>
        <tbody>{detail_html}</tbody>
      </table>
    </div>
  </div>"""


def build_migration_section(drives: list, pressure: dict) -> str:
    """跨盘迁移建议 + 迁移策略分类 + 配置更新提示。"""
    tight = pressure.get("tight_drives", []) or []
    roomy = pressure.get("roomy_drives", []) or []

    if not tight or not roomy:
        return ""

    target = roomy[0] if roomy else "?"

    # 迁移策略分类
    move_items = []       # 可直接移动
    archive_items = []    # 建议归档压缩后移动
    app_guide_items = []  # 需应用内操作

    # 应用识别模式
    app_patterns = {
        "wechat": ("微信", "设置 -> 文件管理 -> 更改"),
        "xwechat": ("微信4.0", "设置 -> 文件管理 -> 更改"),
        "tencent files": ("QQ", "设置 -> 文件管理 -> 个人文件夹"),
        "wxwork": ("企业微信", "设置 -> 文件管理"),
        "steamapps": ("Steam", "设置 -> 存储 -> 添加库文件夹"),
        "epic games": ("Epic Games", "设置 -> 修改安装路径"),
    }

    for d in drives:
        if d.get("drive") in tight:
            letter = d.get("drive", "?")
            files = d.get("top_large_files", []) or []
            for f in files[:8]:
                path = f.get("path", "")
                short = path.split("\\")[-1] if "\\" in path else path
                size = f.get("size_gb", 0)
                cat = f.get("category", "")
                if size <= 0.5 or cat == "system":
                    continue

                lower = path.lower()
                matched_app = None
                for pattern, (app_name, guide) in app_patterns.items():
                    if pattern in lower:
                        matched_app = (app_name, guide)
                        break

                if matched_app:
                    app_name, guide = matched_app
                    app_guide_items.append(
                        f"<tr>"
                        f"<td class='drive-col'>{letter}:</td>"
                        f"<td title='{esc(path)}'>{esc(short)}</td>"
                        f"<td class='size-text'>{size:.1f} GB</td>"
                        f"<td><span class='mig-tag' style='background:#f59e0b1a;color:#f59e0b'>应用内迁移</span></td>"
                        f"<td class='mig-guide'>{esc(app_name)}: {esc(guide)}</td>"
                        f"</tr>"
                    )
                elif any(lower.endswith(ext) for ext in (".zip", ".7z", ".rar", ".iso", ".msi")):
                    archive_items.append(
                        f"<tr>"
                        f"<td class='drive-col'>{letter}:</td>"
                        f"<td title='{esc(path)}'>{esc(short)}</td>"
                        f"<td class='size-text'>{size:.1f} GB</td>"
                        f"<td><span class='mig-tag' style='background:#8b5cf61a;color:#8b5cf6'>归档移动</span></td>"
                        f"<td class='mig-guide'>压缩后移至 {target}: 或外部存储</td>"
                        f"</tr>"
                    )
                else:
                    move_items.append(
                        f"<tr>"
                        f"<td class='drive-col'>{letter}:</td>"
                        f"<td title='{esc(path)}'>{esc(short)}</td>"
                        f"<td class='size-text'>{size:.1f} GB</td>"
                        f"<td><span class='mig-tag' style='background:#10b9811a;color:#10b981'>直接移动</span></td>"
                        f"<td class='mig-guide'>移动到 {target}:\\Migrated\\</td>"
                        f"</tr>"
                    )

    all_items = move_items + archive_items + app_guide_items
    if not all_items:
        return ""

    # 迁移策略汇总
    move_gb = sum(float(r.split("size-text")[1].split(">")[1].split(" GB")[0]) for r in move_items) if move_items else 0
    archive_gb = sum(float(r.split("size-text")[1].split(">")[1].split(" GB")[0]) for r in archive_items) if archive_items else 0
    app_gb = sum(float(r.split("size-text")[1].split(">")[1].split(" GB")[0]) for r in app_guide_items) if app_guide_items else 0

    items_html = "\n".join(all_items)
    return f"""
  <div class="card">
    <div class="card-header"><h2>跨盘迁移建议</h2><span class="badge">从 {''.join(f'{d}:' for d in tight)} 迁移到 {''.join(f'{d}:' for d in roomy)}</span></div>
    <div class="card-body">
      <div class="migration-strategy-grid">
        <div class="mig-strategy-card" style="border-top:3px solid #10b981">
          <div class="mig-strategy-label" style="color:#10b981">直接移动</div>
          <div class="mig-strategy-count">{len(move_items)} 项</div>
          <div class="mig-strategy-size">{move_gb:.1f} GB</div>
          <div class="mig-strategy-desc">用户数据可直接剪切到目标盘</div>
        </div>
        <div class="mig-strategy-card" style="border-top:3px solid #8b5cf6">
          <div class="mig-strategy-label" style="color:#8b5cf6">归档移动</div>
          <div class="mig-strategy-count">{len(archive_items)} 项</div>
          <div class="mig-strategy-size">{archive_gb:.1f} GB</div>
          <div class="mig-strategy-desc">压缩后移至目标盘或外部存储</div>
        </div>
        <div class="mig-strategy-card" style="border-top:3px solid #f59e0b">
          <div class="mig-strategy-label" style="color:#f59e0b">应用内迁移</div>
          <div class="mig-strategy-count">{len(app_guide_items)} 项</div>
          <div class="mig-strategy-size">{app_gb:.1f} GB</div>
          <div class="mig-strategy-desc">需在应用设置中更改存储路径</div>
        </div>
      </div>
      <table style="margin-top:16px">
        <thead><tr><th>源盘</th><th>文件</th><th>大小</th><th>策略</th><th>操作指引</th></tr></thead>
        <tbody>{items_html}</tbody>
      </table>
      <div class="migration-note">
        <strong>迁移后配置更新提示：</strong>
        <ul>
          <li>直接移动：在原位置创建符号链接可保持应用兼容（需管理员权限）</li>
          <li>归档移动：解压时注意路径长度限制（Windows 260 字符）</li>
          <li>应用内迁移：迁移完成后手动删除旧目录释放空间</li>
        </ul>
      </div>
    </div>
  </div>"""


def build_report(data: dict, source: Path) -> str:
    meta = data.get("meta", {})
    drives = data.get("drives", []) or []
    pressure = data.get("pressure", {}) or {}

    drive_cards = build_drive_cards(drives)
    cat_charts_js = build_category_charts_js(drives)
    cat_section = build_category_section(drives)
    files_table = build_large_files_table(drives)
    pressure_section = build_pressure_section(pressure, drives)
    rec_section = build_recommendations_section(drives, source)
    migration_section = build_migration_section(drives, pressure)

    total_drives = len(drives)
    total_capacity = sum(d.get("total_gb", 0) for d in drives)
    total_used = sum(d.get("used_gb", 0) for d in drives)
    total_free = sum(d.get("free_gb", 0) for d in drives)

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>多盘对比报告 · {meta.get('scan_time','')}</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.7/dist/chart.umd.min.js"></script>
<style>
  *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}
  :root {{
    --bg: #f8f9fb; --bg-card: #fff; --border: #e5e8ee; --text: #1a1d26;
    --text-sec: #5f6678; --text-ter: #929aab; --accent: #4f56d9;
    --radius: 16px; --shadow: 0 1px 3px rgba(0,0,0,0.04), 0 1px 2px rgba(0,0,0,0.03);
  }}
  body {{ font-family: -apple-system, BlinkMacSystemFont, system-ui, 'Segoe UI', sans-serif; background: var(--bg); color: var(--text); line-height: 1.6; }}
  .container {{ max-width: 1280px; margin: 0 auto; padding: 0 28px 48px; }}
  .header {{ padding: 48px 0 24px; }}
  .header h1 {{ font-size: 1.65rem; font-weight: 700; letter-spacing: -0.025em; }}
  .header-meta {{ color: var(--text-ter); font-size: 0.82rem; margin-top: 6px; }}

  .summary-grid {{ display: grid; grid-template-columns: repeat(4,1fr); gap: 16px; margin-bottom: 24px; }}
  @media (max-width:768px) {{ .summary-grid {{ grid-template-columns: repeat(2,1fr); }} }}
  .summary-card {{ background: var(--bg-card); border: 1px solid var(--border); border-radius: 12px; padding: 16px 18px; box-shadow: var(--shadow); }}
  .summary-card .label {{ font-size: 0.7rem; text-transform: uppercase; letter-spacing: 0.06em; color: var(--text-ter); margin-bottom: 6px; }}
  .summary-card .value {{ font-size: 1.5rem; font-weight: 700; letter-spacing: -0.02em; }}
  .summary-card .value small {{ font-size: 0.85rem; font-weight: 400; color: var(--text-sec); }}

  .drives-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 16px; margin-bottom: 24px; }}
  .drive-card-mini {{ background: var(--bg-card); border: 1px solid var(--border); border-radius: 12px; padding: 18px; box-shadow: var(--shadow); }}
  .drive-header {{ display: flex; align-items: center; gap: 10px; margin-bottom: 14px; }}
  .drive-letter {{ font-size: 1.3rem; font-weight: 700; }}
  .drive-label {{ color: var(--text-ter); font-size: 0.8rem; flex: 1; }}
  .status-badge {{ font-size: 0.68rem; padding: 2px 10px; border-radius: 100px; font-weight: 600; }}
  .drive-stats {{ display: flex; gap: 16px; margin-bottom: 12px; }}
  .stat {{ display: flex; flex-direction: column; }}
  .stat-val {{ font-size: 1.15rem; font-weight: 700; }}
  .stat-unit {{ font-size: 0.68rem; color: var(--text-ter); }}
  .mini-bar-wrap {{ display: flex; align-items: center; gap: 8px; }}
  .mini-bar {{ flex: 1; height: 8px; background: #f1f3f7; border-radius: 100px; overflow: hidden; }}
  .mini-bar-fill {{ height: 100%; border-radius: 100px; transition: width 0.8s cubic-bezier(0.16,1,0.3,1); }}
  .mini-pct {{ font-size: 0.78rem; color: var(--text-sec); font-weight: 600; min-width: 36px; text-align: right; }}

  .pressure-card {{ background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius); padding: 20px 24px; margin-bottom: 24px; box-shadow: var(--shadow); }}
  .pressure-card h2 {{ font-size: 0.9rem; margin-bottom: 14px; }}
  .pressure-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }}
  .pressure-item {{ border-left: 3px solid; padding: 10px 16px; border-radius: 0 8px 8px 0; background: #f8f9fb; }}
  .pressure-label {{ font-size: 0.75rem; font-weight: 600; text-transform: uppercase; letter-spacing: 0.04em; margin-bottom: 4px; }}
  .pressure-drives {{ font-size: 1.1rem; font-weight: 700; }}
  .pressure-hint {{ margin-top: 12px; color: var(--text-sec); font-size: 0.82rem; }}

  .card {{ background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius); overflow: hidden; box-shadow: var(--shadow); margin-bottom: 24px; }}
  .card-header {{ padding: 18px 22px 12px; display: flex; align-items: center; justify-content: space-between; }}
  .card-header h2 {{ font-size: 0.88rem; font-weight: 600; }}
  .card-header .badge {{ font-size: 0.68rem; padding: 3px 10px; border-radius: 100px; background: #f1f3f7; color: var(--text-ter); font-weight: 500; }}
  .card-body {{ padding: 0 22px 20px; overflow-x: auto; }}
  table {{ width: 100%; border-collapse: separate; border-spacing: 0; font-size: 0.82rem; }}
  thead th {{ text-align: left; padding: 10px 12px; font-weight: 500; font-size: 0.7rem; text-transform: uppercase; letter-spacing: 0.05em; color: var(--text-ter); border-bottom: 2px solid var(--border); white-space: nowrap; }}
  tbody td {{ padding: 9px 12px; border-bottom: 1px solid #eef0f4; color: var(--text-sec); }}
  tbody tr:last-child td {{ border-bottom: none; }}
  tbody tr:hover td {{ background: #f8f9fb; }}
  .drive-col {{ font-weight: 700; color: var(--accent); white-space: nowrap; }}
  .cat-tag {{ display: inline-block; padding: 2px 8px; border-radius: 100px; font-size: 0.66rem; font-weight: 500; background: #eef0fd; color: var(--accent); }}
  .size-text {{ font-weight: 600; color: var(--text); }}

  .cat-charts-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(380px, 1fr)); gap: 16px; margin-bottom: 24px; }}
  .cat-chart-card {{ background: var(--bg-card); border: 1px solid var(--border); border-radius: 12px; padding: 16px 18px; box-shadow: var(--shadow); }}
  .cat-chart-card h3 {{ font-size: 0.8rem; font-weight: 600; margin-bottom: 12px; }}
  .chart-wrap {{ position: relative; height: 220px; }}

  .rec-summary-grid {{ display: grid; grid-template-columns: repeat(4,1fr); gap: 14px; margin-bottom: 16px; }}
  @media (max-width:768px) {{ .rec-summary-grid {{ grid-template-columns: 1fr; }} }}
  .rec-summary-card {{ background: #f8f9fb; border-radius: 12px; padding: 14px 18px; text-align: center; }}
  .rec-label {{ font-size: 0.72rem; font-weight: 600; text-transform: uppercase; letter-spacing: 0.05em; }}
  .rec-count {{ font-size: 1.3rem; font-weight: 700; margin: 4px 0; }}
  .rec-size {{ font-size: 1.1rem; font-weight: 700; }}
  .bucket-tag {{ display: inline-block; padding: 2px 8px; border-radius: 100px; font-size: 0.66rem; font-weight: 600; }}
  .rec-name {{ font-weight: 500; color: var(--text); }}
  .rec-why {{ color: var(--text-ter); font-size: 0.78rem; max-width: 300px; }}

  .migration-strategy-grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 14px; margin-bottom: 8px; }}
  @media (max-width:768px) {{ .migration-strategy-grid {{ grid-template-columns: 1fr; }} }}
  .mig-strategy-card {{ background: #f8f9fb; border-radius: 12px; padding: 14px 18px; text-align: center; }}
  .mig-strategy-label {{ font-size: 0.72rem; font-weight: 600; text-transform: uppercase; letter-spacing: 0.05em; }}
  .mig-strategy-count {{ font-size: 1.2rem; font-weight: 700; margin: 4px 0; }}
  .mig-strategy-size {{ font-size: 1rem; font-weight: 700; }}
  .mig-strategy-desc {{ font-size: 0.72rem; color: var(--text-ter); margin-top: 4px; }}
  .mig-tag {{ display: inline-block; padding: 2px 8px; border-radius: 100px; font-size: 0.66rem; font-weight: 600; white-space: nowrap; }}
  .mig-guide {{ font-size: 0.78rem; color: var(--text-sec); }}
  .migration-note {{ margin-top: 16px; padding: 12px 16px; background: #f8f9fb; border-radius: 8px; font-size: 0.8rem; color: var(--text-sec); }}
  .migration-note ul {{ margin: 6px 0 0 18px; }}
  .migration-note li {{ margin-bottom: 3px; }}
</style>
</head>
<body>
<div class="container">

  <header class="header">
    <h1>多盘空间对比报告</h1>
    <div class="header-meta">扫描时间 {meta.get('scan_time','')} · 耗时 {meta.get('duration_sec',0)}s · {total_drives} 个驱动器</div>
  </header>

  <div class="summary-grid">
    <div class="summary-card">
      <div class="label">驱动器数量</div>
      <div class="value">{total_drives}</div>
    </div>
    <div class="summary-card">
      <div class="label">总容量</div>
      <div class="value">{total_capacity:.1f} <small>GB</small></div>
    </div>
    <div class="summary-card">
      <div class="label">已使用</div>
      <div class="value" style="color:var(--accent)">{total_used:.1f} <small>GB</small></div>
    </div>
    <div class="summary-card">
      <div class="label">剩余可用</div>
      <div class="value" style="color:#10b981">{total_free:.1f} <small>GB</small></div>
    </div>
  </div>

  {pressure_section}

  <div class="drives-grid">
    {drive_cards}
  </div>

  <div class="card">
    <div class="card-header"><h2>各盘分类分布</h2></div>
    <div class="card-body">
      <div class="cat-charts-grid">
        {cat_section}
      </div>
    </div>
  </div>

  {rec_section}

  {migration_section}

  <div class="card">
    <div class="card-header"><h2>各盘大文件 Top 8</h2></div>
    <div class="card-body">
      <table>
        <thead><tr><th>盘符</th><th>文件</th><th>大小</th><th>类别</th></tr></thead>
        <tbody>{files_table}</tbody>
      </table>
    </div>
  </div>

</div>
<script>
{cat_charts_js}
</script>
</body>
</html>"""
    return html


def main():
    parser = argparse.ArgumentParser(description="多盘对比 HTML 报告生成器")
    parser.add_argument("scan_json", help="all_drives_scan.json 路径")
    parser.add_argument("--output", "-o", default="multi_report.html", help="输出 HTML 路径")
    parser.add_argument("--open", action="store_true", help="生成后自动打开浏览器")
    args = parser.parse_args()

    data = load_json(args.scan_json)
    source = Path(args.scan_json).resolve()
    html = build_report(data, source)
    output_path = Path(args.output)
    output_path.write_text(html, encoding="utf-8")
    print(f"多盘报告已生成: {output_path.resolve()}")

    if args.open:
        subprocess.run(["cmd", "/c", "start", "", str(output_path.resolve())], shell=True)


if __name__ == "__main__":
    main()
