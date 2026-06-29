# Disk Space Analyzer Skill — 设计文档

> 日期: 2026-06-28 (V1 Draft)
> 更新: 2026-06-29 (V2)
> 状态: V2 已实现

## 1. 动机与目标

将之前手动执行的磁盘分析（扫描 → 分析 → 清理）流程标准化为可复用的 opencode Skill，让 AI agent 能够自主完成：
1. **全量扫描**指定盘符，快速、准确地采集数据
2. **可视化呈现**，生成交互式 HTML 报告
3. **AI 智能分析**占用模式，给出分类清理建议
4. **协助执行**清理操作（需用户逐项确认）

## 2. 整体架构

```
Disk Space Analyzer/
├── SKILL.md                    # 核心指令：触发条件、工作流、输出契约
├── scripts/
│   ├── scan_disk.ps1           # .NET API 扫描引擎 (PS7 并行 / PS5 兼容)
│   ├── scan_all_drives.ps1     # 全盘扫描调度器
│   ├── inject_recommendations.py # 数据驱动的建议注入
│   ├── plan_cleanup.py         # 决策计划生成器
│   ├── execute_cleanup.py      # 安全执行器 (路径白名单 + 日志)
│   ├── build_report.py         # 单盘 HTML 报告生成器
│   ├── build_multi_report.py   # 多盘对比 HTML 报告生成器
│   └── report_template.html    # 单盘 HTML 报告模板
├── references/
│   ├── cleanup-guide.md        # Windows 清理安全参考指南
│   ├── decision-interview.md   # 决策访谈流程
│   └── windows-space-rules.md  # 规则库
└── docs/spark/
    └── 2026-06-28-disk-analyzer-design.md  # 本文档
```

### 2.1 三层分工

| 层 | 工具 | 职责 |
|----|------|------|
| **采集层** | PowerShell (.NET API) | 流式递归扫描、目录聚合、大文件定位、自动分类 |
| **加工层** | Python (标准库) | 读取 JSON、注入模板、生成交互式 HTML 报告 |
| **分析层** | AI (opencode) | 分析数据模式、分类建议、协助清理执行 |

### 2.2 执行流

```
用户："分析 C 盘"
  → SKILL.md 触发
  → AI 询问扫描深度：快速概览 / 全量扫描
  → AI 执行 scan_disk.ps1 -Drive C → 输出 scan_data.json
  → AI 读取 JSON → 分析占用 → 追加 recommendation_slots 到 JSON
  → AI 执行 build_report.py scan_data.json → report.html
  → AI 自动打开报告（或告知路径）
  → 用户查看报告
  → AI 根据建议逐一询问 → 用户确认 → AI 执行清理
```

### 2.3 数据流

```
scan_disk.ps1
  → scan_data.json
    ├── drive_info:  {total_gb, used_gb, free_gb}
    ├── tree:        [{path, size_gb, pct, children: [...]}]   ← 完整目录树
    ├── large_files: [{path, size_gb, category}]               ← >100MB 文件
    ├── categories:  [{name, size_gb, items: [...]}]           ← 自动归类
    └── flattened:   [{path, size_gb, depth, parent}]          ← 扁平列表供排序

AI 追加 → enriched_data.json
    └── recommendation_slots: [
          {level: "safe",   title, description, size_gb, commands: [...]},
          {level: "caution", title, description, size_gb, commands: [...]},
          {level: "system",  title, description, size_gb, commands: [...]}
        ]

build_report.py enriched_data.json + report_template.html → report.html
```

## 3. PowerShell 扫描脚本 (`scan_disk.ps1`)

### 3.1 设计原则

- **快**：用 .NET 流式 API + 并行顶级目录
- **准**：递归聚合到每个目录，大小精确到 MB
- **全**：记录 100MB+ 大文件，自动分类目录
- **AI 友好**：JSON 结构扁平化，路径语义清晰

### 3.2 用法

```powershell
.\scripts\scan_disk.ps1 -Drive C -OutDir .\
.\scripts\scan_disk.ps1 -Drive D -OutDir .\ -MinLargeMB 200
```

### 3.3 扫描流程

```
1. Get-PSDrive / Get-CimInstance → 驱动基本信息
2. 排除目录: $Recycle.Bin, System Volume Information, Windows.old
3. 根目录顶级文件夹 → ForEach-Object -Parallel (ThrottleLimit=4)
   └─ 递归: [System.IO.Directory]::EnumerateFileSystemEntries
       ├─ 按路径聚合大小 → 构建子树
       ├─ 记录 >MinLargeMB 的文件
       └─ 返回子树根节点
4. 合并并行结果 → 构建完整树
5. 打平树为扁平列表（含 depth, parent 字段，方便 AI 查）
6. 自动分类:
   ├─ system_files:     pagefile.sys, hiberfil.sys, swapfile.sys
   ├─ windows:          C:\Windows
   ├─ programs:         C:\Program Files, C:\Program Files (x86)
   ├─ appdata_local:    AppData\Local
   ├─ appdata_roaming:  AppData\Roaming
   ├─ programdata:      C:\ProgramData
   ├─ user_data:        Users\Desktop, Documents, Downloads 等
   ├─ browser_cache:    Chrome, Edge, Chromium 缓存
   ├─ package_cache:    npm, pip, uv, go-build, cargo
   ├─ wsl:              ext4.vhdx 文件
   └─ other:            未匹配
7. 输出 JSON
```

### 3.4 JSON 输出格式

```json
{
  "meta": {
    "drive": "C:",
    "scan_time": "2026-06-28T10:30:00",
    "duration_sec": 12.4,
    "total_dirs": 8432,
    "total_files": 124581,
    "min_large_mb": 100
  },
  "drive_info": {
    "total_gb": 199.17,
    "used_gb": 143.22,
    "free_gb": 55.94,
    "pct_used": 71.9
  },
  "tree": [
    {
      "path": "C:\\Users",
      "size_gb": 77.3,
      "pct": 38.8,
      "file_count": 48251,
      "children": [
        {
          "path": "C:\\Users\\dsk",
          "size_gb": 76.1,
          "pct": 38.2,
          "children": []
        }
      ]
    }
  ],
  "flattened": [
    {"path": "C:\\Users", "size_gb": 77.3, "depth": 0, "parent": "C:\\"},
    {"path": "C:\\Users\\dsk", "size_gb": 76.1, "depth": 1, "parent": "C:\\Users"},
    {"path": "C:\\Users\\dsk\\AppData", "size_gb": 52.5, "depth": 2, "parent": "C:\\Users\\dsk"}
  ],
  "large_files": [
    {"path": "C:\\pagefile.sys", "size_gb": 19.4, "size_mb": 19865, "category": "system"},
    {"path": "C:\\hiberfil.sys", "size_gb": 5.5, "size_mb": 5632, "category": "system"}
  ],
  "categories": [
    {"name": "appdata_local", "display": "AppData\\Local", "size_gb": 49.5, "pct": 24.9, "items": [...]},
    {"name": "windows", "display": "Windows 系统", "size_gb": 23.6, "pct": 11.9, "items": [...]},
    {"name": "system_files", "display": "系统隐藏文件", "size_gb": 24.9, "pct": 12.5, "items": [...]},
    {"name": "programs", "display": "应用程序", "size_gb": 10.9, "pct": 5.5, "items": [...]},
    {"name": "user_data", "display": "用户数据", "size_gb": 27.8, "pct": 14.0, "items": [...]},
    {"name": "package_cache", "display": "包管理缓存", "size_gb": 8.5, "pct": 4.3, "items": [...]},
    {"name": "browser_cache", "display": "浏览器缓存", "size_gb": 4.7, "pct": 2.4, "items": [...]},
    {"name": "other", "display": "其他", "size_gb": "3.6", "pct": 1.8, "items": [...]}
  ],
  "recommendation_slots": []
}
```

### 3.5 关键优化 (V2 已实现)

- `[System.IO.Directory]::EnumerateFileSystemEntries` + `[System.IO.EnumerationOptions]`
  替代 `Get-ChildItem`，减少对象创建开销
- `ForEach-Object -Parallel` (PS7+, ThrottleLimit=4) 对顶级目录并行扫描；
  PS5.1 自动回退为顺序模式
- `scan_all_drives.ps1` 自动检测并优先使用 `pwsh` (PS7)
- 大文件检测默认阈值 100MB，可自定义
- 错误计数记录到 `meta.error_count`，不再完全静默
- 输出包含 `flattened` 扁平列表字段

## 4. Python 报告生成器 (`build_report.py`)

### 4.1 设计原则

- **零额外依赖**：只使用 Python 标准库
- **模板驱动**：读取 `report_template.html`，用 `string.Template` 替换占位符
- **AI 协作**：预留 AI 建议插槽，读取即渲染
- **自包含输出**：报告是单文件 HTML，内嵌所有 CSS/JS/数据

### 4.2 用法

```bash
python scripts\build_report.py scan_data.json --output report.html
python scripts\build_report.py scan_data.json --output report.html --open
```

### 4.3 处理流程

```
1. 读取 scan_data.json
2. 读取 report_template.html
3. JSON → JS 数据变量注入:
   ├─ DRIVE_INFO  → 仪表盘 header
   ├─ CATEGORIES  → 环形图 + 条形图
   ├─ TREE_DATA   → treemap (递归降维到 2 层)
   ├─ FLATTENED   → Top 20 目录表格
   ├─ LARGE_FILES → Top 20 大文件表格
   ├─ TREE_HTML   → 可折叠目录树 (预渲染 HTML)
   └─ AI_RECS     → 建议区块 (如果有)
4. 输出 report.html
```

### 4.4 模板替换

```python
from string import Template
import json

with open("report_template.html", "r", encoding="utf-8") as f:
    template = Template(f.read())

report = template.safe_substitute(
    DRIVE_INFO=json.dumps(drive_info),
    CATEGORY_DATA=json.dumps(categories),
    TREE_DATA=json.dumps(tree_for_treemap),
    LARGE_FILES=json.dumps(large_files),
    TABLE_ROWS=html_rows,
    TREE_HTML=tree_html,
    AI_RECOMMENDATIONS=ai_html or ""
)
```

## 5. HTML 报告模板 (`report_template.html`)

### 5.1 布局

```
[HEADER]      盘符 / 总容量 / 已用 / 进度条 / 元数据
[CHARTS ROW]  环形图 + 分类条形图 (Chart.js)
[TREEMAP]     方块占比图 (Chart.js Treemap)
[TABLES ROW]  Top 20 目录 + Top 20 大文件 (可排序)
[AI SECTION]  三大类建议卡片 (安全 / 需确认 / 系统)
[DIR TREE]    完整目录树 (可折叠 <details>)
[FOOTER]      生成信息 + 免责
```

### 5.2 技术选型

| 元素 | 库/技术 | 版本 |
|------|---------|------|
| 图表 | Chart.js (CDN) | 4.x |
| Treemap | Chart.js Treemap 插件 (CDN) | 3.x |
| 配色 | 暗色背景 + 语义色盘 | — |
| 字体 | system-ui / monospace | — |
| 表格排序 | 原生 JS | — |
| 目录树 | `<details>` + `<summary>` | 原生 HTML |
| 响应式 | CSS Grid + Flexbox | — |

### 5.3 配色方案 (暗色)

```
背景:       #0f1117
卡片/面板:  #1a1d27
边框:       #2a2d3a
文本主:     #e8eaed
文本次:     #9aa0a6

语义色:
  safe (绿):   #22c55e
  caution (黄): #eab308
  system (蓝): #3b82f6
  other (灰):  #6b7280

分类色盘 (用于 Treemap / 饼图):
  Users:     #6366f1 (靛)
  Windows:   #3b82f6 (蓝)
  Programs:  #f59e0b (琥珀)
  AppData:   #8b5cf6 (紫)
  System:    #ef4444 (红)
  Cache:     #14b8a6 (青)
  Other:     #6b7280 (灰)
```

### 5.4 交互功能

- 所有图表 hover 显示详细数值和路径
- 表格按列排序（点击表头切换升降序）
- treemap 逐层钻取（点击方块进入子目录，面包屑返回）
- 目录树原生展开/折叠
- 响应式布局：桌面 1200px+ / 平板 768px+ / 手机 <768px

## 6. cleanup-guide.md（清理安全参考）

Skill 标准流程中需要的参考文档，内容包括：

```
┌────────────────────────────────────────────────┐
│  Windows 清理安全分类                           │
├────────────────────────────────────────────────┤
│  ✅ 安全清理 (AI 可直接执行)                     │
│   ├─ 回收站: cmd /c rd /s C:\$Recycle.Bin     │
│   ├─ Temp: Remove-Item $env:TEMP\*             │
│   ├─ npm cache: npm cache clean --force         │
│   ├─ pip cache: pip cache purge                 │
│   ├─ uv cache: uv cache clean                   │
│   ├─ Windows 更新缓存: 停服 → 删 → 启服        │
│   ├─ Prefetch: C:\Windows\Prefetch\*            │
│   └─ 缩略图缓存: cleanmgr /sagerun             │
│                                                │
│  ⚠️ 需用户确认                                 │
│   ├─ WSL 虚拟磁盘 (占用大，删了重配置)          │
│   ├─ 旧系统备份 Windows.old                     │
│   ├─ 休眠文件 (关快速启动)                      │
│   ├─ 浏览器配置文件 (Chrome/Firefox)           │
│   └─ 应用缓存 (Kingsoft/QQ/WeChat)              │
│                                                │
│  🔧 系统优化建议                                │
│   ├─ pagefile.sys 手动设大小                    │
│   ├─ hiberfil.sys 减半                         │
│   ├─ 系统还原点管理                             │
│   └─ 磁盘压缩 / CompactOS                       │
└────────────────────────────────────────────────┘
```

## 7. SKILL.md 工作流设计

### 7.1 触发条件

```
当用户提到：分析磁盘 / 清理C盘 / 磁盘空间不足 / 硬盘满了
或涉及以下操作：扫描磁盘、查看存储占用、释放空间
```

### 7.2 工作流

```
1. 用户触发 → 询问扫描深度
   ├─ "快速概览" → 执行 scan_disk.ps1 -Quick
   └─ "全量扫描" → 执行完整扫描

2. 全量扫描流程:
   a. 执行 scan_disk.ps1 -Drive <盘符>
   b. 读取 scan_data.json
   c. 分析 JSON，给出中间结论
   d. 追加 recommendation_slots 到 JSON
   e. 执行 build_report.py 生成报告
   f. 打开报告（浏览器或 VS Code 预览）

3. 分析报告 → 分类建议:
   a. 向用户展示三大类建议
   b. 逐项确认后执行清理命令
   c. 清理后重新扫描验证

4. 输出清理报告
```

## 8. V2 变更记录

| 变更 | V1 | V2 |
|------|----|----|
| 扫描引擎 | Get-ChildItem 递归 | .NET API + PS7 并行 |
| 建议生成 | 硬编码应用名和固定估算 | 基于扫描数据动态推断 |
| 术语 | safe/caution/system | safe/recommended/deep (全链路统一) |
| 执行层 | 无脚本，Agent 手搓 | execute_cleanup.py (白名单+日志) |
| 多盘报告 | 无 | build_multi_report.py |
| 路径解析 | 相对路径 bug | 相对于输入 JSON 目录解析 |
| 错误处理 | 完全静默 | meta.error_count 计数 |
| 输出字段 | 缺 flattened | 包含 flattened 扁平列表 |

## 9. 未来扩展

- 文件版本历史 / 增量扫描
- 定时扫描监控 + 告警
- 清理前创建还原点
- 报告导出为 PDF

## 10. 设计决策记录

| 决策 | 选项 | 选择 | 理由 |
|------|------|------|------|
| 扫描引擎 | Python / PowerShell | PowerShell | .NET API 速度最快，零依赖 |
| 报告生成 | Jinja2 / string.Template | string.Template | 零依赖，够用 |
| 图表库 | D3.js / Chart.js / ECharts | Chart.js | 轻量、CDN、Treemap 插件 |
| 报告形态 | 单 HTML / 多 HTML / PDF | 单 HTML | 自包含，开箱即看 |
| 并行方式 | Runspace / -Parallel | -Parallel (PS7) + 顺序回退 (PS5) | 兼容性优先 |
| AI 接口 | 直接写 JSON / 塞报告注释 | 写 JSON 追加 | 结构化，AI 易读 |
| 执行安全 | Agent 手搓 / 脚本封装 | execute_cleanup.py 白名单 | 最危险的一步必须有工具兜底 |
| 术语统一 | safe/caution/system | safe/recommended/deep | 与 cleanup_plan.json 一致 |
