# Windows Space Doctor 规则库

本文件用于把 Windows 磁盘占用翻译成可决策的清理、迁移、优化建议。目标不是“看到大就删”，而是让用户回答自己能判断的问题，再由 Agent 选择安全操作。

## 风险等级

| 等级 | 含义 | 是否可自动执行 |
|---|---|---|
| `safe` | 缓存、临时文件、旧安装包、可重建数据 | 用户同意“保守清理”后可批量执行 |
| `confirm` | 需要用户判断是否还使用、是否可迁移 | 必须逐项确认 |
| `admin` | 需要管理员权限或会改变系统状态 | 必须单独说明影响 |
| `manual` | 建议用户在应用内操作，Agent 只指导 | 不直接执行 |
| `forbidden` | 容易破坏系统或用户数据 | 不执行，只解释 |

## 通用用户场景

### Windows 系统

| 模式 | 识别线索 | 用户问题 | 建议 |
|---|---|---|---|
| 休眠文件 | `C:\hiberfil.sys` | 你是否使用休眠或依赖快速启动？ | 不用时可 `powercfg -h off`，否则只说明 |
| 虚拟内存 | `C:\pagefile.sys` | 是否经常跑大型软件/游戏/模型？ | 通常不建议自动改，给手动步骤 |
| Windows 更新缓存 | `C:\Windows\SoftwareDistribution\Download` | 是否接受下次更新重新下载？ | 可清理，但需管理员 |
| WinSxS | `C:\Windows\WinSxS` | 无需问用户 | 不手动删除，只建议 DISM/磁盘清理 |
| DriverStore | `C:\Windows\System32\DriverStore` | 最近是否驱动异常/需要回滚？ | 默认不动，只报告 |
| 系统还原点 | shadow copies / System Volume Information | 是否愿意放弃旧还原点？ | 深度整理项，需单独确认 |

### 用户文件

| 模式 | 识别线索 | 用户问题 | 建议 |
|---|---|---|---|
| 下载目录 | `Downloads` 大、安装包/压缩包多 | 下载里的安装包、压缩包还要吗？ | 可删除或迁移到非系统盘 |
| 桌面堆积 | `Desktop` 大 | 桌面文件是否可以归档到 D/E 盘？ | 迁移，不直接删除 |
| 视频/素材 | `.mp4`, `.mov`, `.psd`, `.zip`, `.7z` | 这些大文件是否还需要？ | 生成候选清单，让用户选 |
| 回收站 | `$Recycle.Bin` | 回收站是否可以清空？ | safe |

### 聊天和办公软件

| 软件 | 常见路径/线索 | 用户问题 | 建议 |
|---|---|---|---|
| 微信 | `WeChat Files`, `xwechat_files` | 聊天文件是否需要保留？是否可迁移到 D/E 盘？ | 优先迁移，不删聊天记录 |
| QQ/TIM | `Tencent Files` | 文件接收目录是否可清理/迁移？ | 迁移或按文件类型筛选 |
| 企业微信 | `WXWork`, `WeCom` | 工作文件是否需要保留？ | 默认不删，只迁移或打开应用内清理 |
| 钉钉/飞书 | `DingTalk`, `Lark`, `Feishu` | 缓存是否可以清理？ | 清缓存，不动账号数据 |

### 浏览器

| 项 | 是否清理 | 注意 |
|---|---|---|
| Cache / Code Cache / GPUCache / ShaderCache | 可清理 | 可能导致首次打开网页变慢 |
| Cookies / Local Storage / Login Data / Extensions | 禁止自动删除 | 会影响登录态、扩展和网站数据 |

### 游戏和媒体软件

| 软件 | 用户问题 | 建议 |
|---|---|---|
| Steam/Epic | 游戏是否可迁移到空间更大的盘？ | 使用客户端迁移库，不直接移动目录 |
| 剪映/Adobe/达芬奇 | 缓存、代理、导出文件是否可清？ | 优先应用内清理，必要时迁移缓存目录 |
| 网盘/OneDrive | 是否需要本地常驻？ | 改为按需同步，谨慎删除本地文件 |

## 开发者场景

| 类型 | 识别线索 | 用户问题 | 建议 |
|---|---|---|---|
| WSL | `.vhdx`, `AppData\Local\wsl` | WSL 是否仍在使用？是否接受关闭 WSL 后压缩？ | `wsl --shutdown` 后压缩，不删除 vhdx |
| Docker | `DockerDesktop`, `docker_data.vhdx`, images | Docker 是否在用？无用镜像/容器是否可删？ | 通过 Docker CLI prune，先列清单 |
| Node | `node_modules`, npm/pnpm/yarn cache | 项目是否还在用？ | 缓存可清；项目 node_modules 需确认 |
| Python | pip/conda/uv cache, envs | 环境是否仍在用？ | 缓存可清；环境需确认 |
| IDE | VS Code / JetBrains cache | 是否可清缓存？ | 清缓存，不动配置/插件 |
| AI 模型 | HuggingFace, Ollama, ComfyUI, Stable Diffusion | 模型是否还需要？ | 生成模型清单，用户选择删除/迁移 |
| Git 仓库 | `.git`, build/dist/cache | 项目是否仍在开发？ | build/cache 可清；仓库不删 |

## 决策原则

1. 用户只回答“是否还用、是否可迁移、是否接受重启/关闭软件”。
2. Agent 负责把答案翻译成命令、脚本、应用内步骤。
3. 默认保留用户数据；对用户文件只做候选清单，不自动删除。
4. 虚拟磁盘默认只压缩或迁移，不直接删除本体。
5. Windows 系统目录默认不手动删除。
6. 每个执行动作必须写日志，并在执行后复扫验证。
