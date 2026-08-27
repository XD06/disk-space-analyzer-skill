# Disk Space Analyzer

> Windows 磁盘空间管理 Agent Skill —— 不只是"删大文件"，而是诊断→解释→决策→清理→迁移→归档→复查的完整磁盘管理工作流。

## 这是什么

一个为 AI Agent（Claude Code / CatPaw / Codex 等）设计的 Skill，让 Agent 像一位经验丰富的"磁盘医生"一样工作。磁盘空间问题不只是"删与不删"，更多时候是：

- **迁移** — 把有用但占地方的数据搬到其他盘（聊天文件、游戏库、模型文件）
- **归档** — 压缩不常用的大文件/旧项目，释放活跃空间
- **整合** — 消除重复依赖（多个 node_modules）、清理旧版本 SDK
- **清理** — 安全删除可重建的缓存和临时文件
- **优化** — 压缩 WSL/Docker 虚拟磁盘、调整系统文件

本 Skill 覆盖以上全部场景：

1. **诊断** — 扫描所有固定磁盘，识别空间压力分布
2. **解释** — 用自然语言告诉用户"为什么满了"
3. **决策** — 问用户能回答的问题（"WSL 还用吗？""下载能迁到 D 盘吗？"）
4. **清理** — 安全删除缓存/临时文件（可自动执行）
5. **迁移** — 把用户数据移动到其他盘（支持符号链接保持兼容）
6. **归档** — 压缩旧项目/大文件后移至冷存储
7. **复查** — 重新扫描，对比前后效果

## 核心特性

### 完整对账承诺

扫描器的第一职责是回答"已用容量到底由什么构成"：**各项分类之和 + 无法访问目录 + NTFS 开销 = 实际已用容量**（误差 < 0.5 GB）。全深度扫描、不限制层数、无权限目录逐个列出 —— 绝不出现"不可访问系统区域"这种模糊大桶。（历史教训：旧版 MaxDepth=4 截断曾把 96 GB 用户数据误报为系统占用。）

### 高性能扫描引擎（Python，v2）

| 特性 | 说明 |
|------|------|
| 全深度扫描 | 不限层数，百万级文件的整盘扫描约 20~60 秒 |
| `os.scandir` 多线程 | 目录枚举缓存大小，不逐文件开句柄；8~16 线程 |
| 互斥完备分类 | 每字节恰好归一类（AppData\Local/Roaming、系统、休眠文件…），对账闭合 |
| 无法访问目录显式化 | 逐个记录；管理员权限下自动测卷影副本（系统还原点） |
| junction/符号链接跳过 | 防止重复计数 |
| 进度输出 | 每 2 秒一行 `[进度]`；结束打印 `=== SCAN COMPLETE ===` 便于轮询 |
| UTF-8 全链路 | 脚本内置 reconfigure，PowerShell/Git Bash 管道不乱码 |
| "其中"交叉透视 | WSL 虚拟磁盘 / node_modules / 聊天文件 / AI 模型等跨目录汇总 |

### 四级管理分类

| 桶 | 含义 | 自动执行 | 示例 |
|----|------|----------|------|
| `safe` | 缓存、临时文件、可重建数据 | 用户确认后可批量执行 | Temp、浏览器缓存、npm cache、回收站 |
| `recommended` | 需用户判断的迁移/优化操作 | 逐项确认，支持自动迁移 | 聊天文件迁移、游戏库迁移、WSL 压缩 |
| `archive` | 归档/重整建议 | 逐项确认，支持自动归档 | 旧项目 node_modules、大型 ISO、重复依赖 |
| `deep` | 系统级操作，需管理员权限 | 显式确认 | pagefile 调整、关闭休眠、Windows 更新缓存 |

### 数据驱动建议

不硬编码任何应用名或固定估算值。所有建议从实际扫描数据动态推断：

**清理类：**
- 浏览器缓存：Chrome / Edge / Brave / Firefox 的 Cache / Code Cache / GPUCache / CacheStorage
- 包管理器缓存：npm / pip / uv / yarn / pnpm / go-build / cargo
- 回收站、临时文件

**迁移类：**
- 聊天文件迁移：微信 / QQ / 企业微信（自动生成应用内操作指引）
- 游戏库迁移：Steam / Epic（自动生成客户端操作指引）
- AI 模型文件：HuggingFace / Ollama / ComfyUI
- 下载/桌面大文件

**归档/重整类：**
- 旧项目开发产物：node_modules / target / dist / build / __pycache__
- 大型安装包/ISO/压缩包
- 重复 node_modules 依赖（建议 pnpm 替代）
- 多版本 SDK/运行时（nvm / pyenv / sdkman 旧版本）

**系统优化类：**
- WSL 虚拟磁盘压缩（检测 .vhdx，估算 30% 可回收空洞）
- Docker 数据 prune
- pagefile / hiberfil / Windows 更新缓存

### 安全执行层

**清理执行器** (`execute_cleanup.py`)：

| 机制 | 说明 |
|------|------|
| 路径白名单 | 只允许删除已知安全根路径（Temp、浏览器缓存、包管理器缓存、回收站） |
| 禁止模式 | 永远不触碰用户数据、Cookies、Login Data、WinSxS、System32、.vhdx |
| 进程检查 | 执行前检测浏览器/微信/Docker 是否在运行 |
| 前后对比 | 每个操作记录执行前后的可用空间 |
| 结构化日志 | 所有操作写入 `cleanup_log.json` |
| Dry-run | `--dry-run` 模式预览不删除 |

**迁移执行器** (`execute_migration.py`)：

| 机制 | 说明 |
|------|------|
| 源路径校验 | 只迁移用户数据（Users\、ProgramData\），不碰系统文件 |
| 目标空间检查 | 迁移前检查目标盘剩余空间是否充足 |
| 进程检查 | 迁移前检测相关应用是否在运行 |
| 应用内操作指引 | 微信/QQ/Steam 等自动生成操作步骤，不盲目移动 |
| 符号链接支持 | `--symlink` 在原位置创建链接，保持应用兼容 |
| 归档压缩 | `--mode archive` 压缩后移动，节省目标盘空间 |
| 前后空间记录 | 记录源盘和目标盘的可用空间变化 |
| 结构化日志 | 所有操作写入 `migration_log.json` |
| Dry-run | `--dry-run` 模式预览不移动 |

### 可视化报告

**单盘报告**（`report.html`）：
- Chart.js 分类饼图 + Treemap
- Top 20 目录可排序表格
- 大文件表格
- 可展开目录树
- AI 管理建议四栏展示
- 清理前后对比

**多盘对比报告**（`multi_report.html`）：
- 每盘分类饼图对比
- 磁盘压力分析（紧张 vs 宽裕）
- 管理建议汇总（四类桶跨盘汇总）
- **跨盘迁移决策矩阵**（直接移动 / 归档移动 / 应用内迁移）
- 迁移后配置更新提示

## 快速开始

### 前置条件

- Windows 10/11
- Python 3.10+（仅标准库，无需安装第三方包）

### 全盘管理工作流

```bash
cd "path\to\Disk Space Analyzer"

# Step 1: 扫描所有固定磁盘（全深度，约每盘 0.5~1 分钟）
python scripts/scan.py --all --out-dir .\scan_output

# Step 2: 注入建议（每份 <盘>_drive/scan_data.json）
python scripts/inject_recommendations.py .\scan_output\C_drive\scan_data.json

# Step 3: 生成管理计划（包含清理+迁移+归档建议）
python scripts/plan_cleanup.py .\scan_output\all_drives_scan.json --output .\scan_output\cleanup_plan.json

# Step 4: 一键人类可读结论（完整对账表，直接转述给用户）
python scripts/summarize.py .\scan_output\C_drive\scan_data.json

# Step 5: 生成多盘对比报告
python scripts/build_multi_report.py .\scan_output\all_drives_scan.json --output .\scan_output\multi_report.html

# Step 6: 预览安全清理（每个路径标 [OK]/[SKIP+原因]，不实际删除）
python scripts/execute_cleanup.py .\scan_output\cleanup_plan.json --bucket safe --dry-run

# Step 7: 执行安全清理（输出"预计 vs 实际释放"对比）
python scripts/execute_cleanup.py .\scan_output\cleanup_plan.json --bucket safe

# Step 8: 预览/执行文件迁移
python scripts/execute_migration.py .\scan_output\cleanup_plan.json --bucket recommended --target-drive D --dry-run
python scripts/execute_migration.py .\scan_output\cleanup_plan.json --bucket recommended --target-drive D

# Step 9: 归档旧项目/大文件
python scripts/execute_migration.py .\scan_output\cleanup_plan.json --bucket archive --target-drive D --mode archive
```

### 单盘工作流

```bash
# 扫描单个驱动器（全深度 + 完整对账）
python scripts/scan.py --drive C --out-dir .\scan_output\C_drive

# 注入管理建议
python scripts/inject_recommendations.py .\scan_output\C_drive\scan_data.json

# 生成 HTML 报告（图表库已内联，双击即可打开）
python scripts/build_report.py .\scan_output\C_drive\scan_data.json --output .\scan_output\C_drive\report.html

# 一键结论
python scripts/summarize.py .\scan_output\C_drive\scan_data.json
```

### 手动迁移单个目录

```powershell
# 直接移动
python scripts\execute_migration.py --source "C:\Users\xxx\Downloads" --target-drive D

# 压缩归档后移动
python scripts\execute_migration.py --source "C:\Users\xxx\old_project" --target-drive D --mode archive

# 移动并创建符号链接（需管理员权限）
python scripts\execute_migration.py --source "C:\Users\xxx\SteamLibrary" --target-drive D --symlink
```

## 项目结构

```
Disk Space Analyzer/
├── SKILL.md                          # Agent Skill 定义文件（工作流 + 输出契约）
├── README.md                         # 本文件
├── scripts/
│   ├── scan.py                       # 主扫描器（全深度、多线程、完整对账）
│   ├── summarize.py                  # 一键人类可读结论（完整构成表 + 透视）
│   ├── scan_disk.ps1                 # [已弃用] 旧 PS 扫描器（深度截断，勿用）
│   ├── scan_all_drives.ps1           # [已弃用] 旧 PS 全盘扫描器（勿用）
│   ├── inject_recommendations.py     # 数据驱动建议注入（清理/迁移/归档/系统 四类）
│   ├── plan_cleanup.py               # 管理计划生成器（四级桶 + 决策问题 + 动作去重）
│   ├── execute_cleanup.py            # 安全清理执行器（白名单 + 预览 + 诚实汇报）
│   ├── execute_migration.py          # 文件迁移/归档执行器（移动/压缩/符号链接）
│   ├── build_report.py               # 单盘 HTML 报告生成器（图表库内联）
│   ├── build_multi_report.py         # 多盘对比 HTML 报告生成器（含迁移决策矩阵）
│   ├── report_template.html          # 单盘报告 HTML 模板（对账瀑布 + 下钻树）
│   ├── server.py                     # 交互式 Web 服务（报告 + 三级删除面板）
│   └── session_log.py                # 会话日志（跨脚本累积）
├── assets/                           # Chart.js 等静态资源（构建报告时内联）
├── references/
│   ├── windows-space-rules.md        # Windows 空间规则库（风险等级 + 识别模式）
│   ├── windows-data-layout.md        # Windows 数据布局与分级参考
│   ├── decision-interview.md         # 决策访谈流程（用户问题模板）
│   └── cleanup-guide.md              # 清理操作安全参考
└── docs/
    └── spark/
        └── 2026-06-28-disk-analyzer-design.md  # 设计文档
```

## 输出文件说明

### `scan_data.json`

单盘扫描结果：对账数据 + 互斥分类 + 可下钻树 + 大文件/目录 + 四类建议。

```json
{
  "meta": { "drive": "C", "duration_sec": 22.5, "total_dirs": 166362,
             "total_files": 1138725, "scanner": "python-scandir-v2",
             "admin": false, "denied_count": 138 },
  "drive_info": { "total_gb": 199.17, "used_gb": 153.44, "free_gb": 45.73, "pct_used": 77.0 },
  "reconciliation": {
    "used_bytes": 164803581952, "scanned_bytes": 158785000000,
    "unaccounted_gb": 5.59, "denied_count": 138, "sum_check": "ok",
    "rows": [
      { "label": "用户 AppData\\Local", "size_gb": 51.7, "pct": 33.7, "kind": "category" },
      { "label": "无法访问目录 + NTFS 开销", "size_gb": 5.6, "kind": "residual" }
    ]
  },
  "categories": [{ "name": "user_local", "display": "用户 AppData\\Local", "size_gb": 51.7 }],
  "tree": [{ "path": "C:\\Users", "size_gb": 97.67, "children": [] }],
  "largest_dirs": [{ "path": "C:\\Users\\dsk\\AppData\\Local", "size_gb": 51.68, "depth": 4 }],
  "large_files": [{ "path": "C:\\...\\ext4.vhdx", "size_gb": 12.5, "category": "wsl" }],
  "notable": [{ "name": "WSL 虚拟磁盘目录", "size_gb": 13.3, "count": 5 }],
  "denied_dirs": ["C:\\System Volume Information"],
  "recommendations": { "safe": [], "recommended": [], "archive": [], "deep": [] }
}
```

### `all_drives_scan.json`

全盘汇总，包含每盘引用、压力分析。

### `cleanup_plan.json`

管理计划，包含四级桶分类、用户决策问题、动作明细。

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
  "buckets": { "safe": [], "recommended": [], "archive": [], "deep": [] }
}
```

### `cleanup_<时间戳>.json`

清理执行日志，带时间戳写入；dry-run 写独立的 `cleanup_dryrun_<时间戳>.json`，
绝不覆盖真实执行记录；另有 `cleanup_log_latest.json` 指向最新真实执行。
记录每个操作的预计/实际释放、前后空间、被占用跳过数、错误。

### `migration_log.json`

迁移执行日志，记录每个操作的前后空间（源盘+目标盘）、迁移大小、符号链接状态。

```json
{
  "migration_time": "2026-06-29 22:00:00",
  "target_drive": "D",
  "mode": "move",
  "total_moved_gb": 25.5,
  "manual_guide_count": 2,
  "results": [
    {
      "name": "迁移聊天文件",
      "status": "manual_guide",
      "app_name": "微信",
      "guide": "1. 打开微信 -> 设置 -> ..."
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
      "target_free_after_gb": 487.7
    }
  ]
}
```

## 技术亮点

- **完整对账**：互斥完备的分类体系（每字节恰好一类）+ 无权限目录显式记录 + 残差单列，报告首页即对账瀑布表
- **`os.scandir` 线程池扫描**：目录枚举自带文件大小缓存（不逐文件开句柄），百万文件整盘 20~60 秒
- **树剪枝而非截断**：树上只保留 ≥10MB 的节点，但节点大小是全深度子树总量 —— 展示可控且数字准确
- **"其中"交叉透视**：WSL/node_modules/聊天文件/AI 模型等跨目录决策要点，不破坏对账分区
- **执行前预览**：白名单外的路径提前标 [SKIP+原因]，无静默跳过
- **诚实汇报**：预计 vs 实际释放对比、被占用文件计数、关闭应用提示
- **日志防覆盖**：时间戳命名 + dry-run 独立前缀 + 稳定指针文件
- **建议去重算法**：`_deduplicate_nodes` 同时处理同路径去重和父子嵌套消解
- **迁移策略分类**：自动识别"直接移动 / 归档压缩 / 应用内操作"三种迁移场景
- **符号链接兼容**：迁移后可选创建符号链接，保持应用路径兼容性
- **全链路 UTF-8**：脚本内置 reconfigure + UTF-8 无 BOM JSON + 静态报告内联图表库（双击可开）

## 迁移与归档能力详解

这是本 Skill 区别于普通"清理工具"的核心能力：

### 迁移策略自动分类

| 策略 | 适用场景 | 执行方式 |
|------|----------|----------|
| **直接移动** | 用户数据（Downloads、Desktop 的大文件） | `shutil.move` + 可选符号链接 |
| **归档压缩** | 旧项目、ISO 镜像、大型压缩包 | `zipfile` 压缩后移动，可选删除原目录 |
| **应用内迁移** | 微信/QQ/Steam/Epic 等有专用存储路径的应用 | 生成操作指引，不自动移动 |

### 迁移安全机制

- **源路径白名单**：只允许 `Users\` 和 `ProgramData\` 下的路径
- **禁止迁移列表**：系统目录、Program Files、虚拟磁盘、系统文件
- **目标空间预检**：迁移前检查目标盘是否有足够空间
- **进程检测**：相关应用运行时跳过迁移
- **路径映射日志**：记录原路径 → 新路径，支持追踪和回滚

### 归档/重整建议

- **旧项目开发产物**：检测 node_modules / target / dist / build，建议归档或用工具重建
- **大型安装包**：检测 .iso / .msi / .exe / .zip，建议移至外部存储
- **重复依赖**：检测多个 node_modules，建议 pnpm 替代或用 npkill 清理
- **多版本 SDK**：检测 nvm / pyenv / sdkman 中的旧版本，建议清理

## 作为 Agent Skill 使用

将本目录添加到 Agent 的 skills 路径下，Agent 会自动读取 `SKILL.md` 并按工作流执行。

支持的工作流触发词：

- "磁盘空间不够了" / "C 盘满了" / "清理电脑"
- "看看 D 盘空间" / "为什么 C 盘这么满"
- "安全清理缓存" / "迁移文件到 D 盘"
- "整理旧项目" / "归档大文件" / "整合重复依赖"

## License

MIT
