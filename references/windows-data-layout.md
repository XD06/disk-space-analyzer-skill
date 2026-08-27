# Windows 数据布局与分级参考

分析 Windows 扫描结果时由 agent 读取。讲"东西存在哪、怎么辨认、归哪一级"。

## 关键目录

| 目录（环境变量） | 装什么 | 典型分级 |
|---|---|---|
| `%LOCALAPPDATA%`（`C:\Users\<u>\AppData\Local`） | 浏览器缓存、应用数据、Temp，最大头 | 缓存 🟢 / 应用数据 🟡 |
| `%LOCALAPPDATA%\Temp`、`%TEMP%` | 临时文件 | 🟢 |
| `%APPDATA%`（Roaming） | 应用配置/数据 | 🟡 |
| 浏览器缓存 `%LOCALAPPDATA%\Google\Chrome\User Data\*\Cache` | 浏览器缓存 | 🟢 |
| 浏览器 `User Data\<Profile>`（非 Cache 部分） | 书签/登录态/扩展 | 🟡 |
| `%USERPROFILE%\.cache` | 通用开发缓存 | 🟢 |
| `%USERPROFILE%\.npm`、`.gradle`、`.m2`、`.nuget\packages` | 开发缓存 | 🟢 |
| `%USERPROFILE%\Downloads` | 下载文件 | 🟡 |
| `C:\Program Files`、`Program Files (x86)` | 应用本体 | 🔴 |
| `C:\$Recycle.Bin` | 回收站 | 🟢（清空安全） |
| `C:\Users\<u>\Desktop` | 桌面文件 | 🟡 |

## 大文件类型与分级

| 类型 | 典型位置 | 分级 | 处置 |
|------|---------|------|------|
| WSL 虚拟磁盘 (.vhdx) | `%LOCALAPPDATA%\wsl` | 🟡 | 确认是否在用，compact 或 unregister |
| Docker 镜像/容器 | `%USERPROFILE%\.docker` | 🟡 | `docker system prune` |
| AI 模型文件 | `%USERPROFILE%\.cache\huggingface`、`ollama` | 🟡 | 确认哪些模型在用 |
| 聊天文件（微信/QQ） | `%USERPROFILE%\Documents\WeChat Files` | 🟡 | 应用内迁移到其他盘 |
| node_modules | 各项目目录 | 🟡 | 不活跃项目可归档清理 |
| 安装包残留 (.exe/.msi) | `Downloads`、`Desktop` | 🟢 | 已装完的可删 |
| hiberfil.sys、pagefile.sys | C:\ 根目录 | 🔴 | 系统管理，不手删 |

## 安全红线

- **绝不能手删**：`WinSxS`、`System32`、`DriverStore`
- **不可直接删**：`.vhdx` / `.vhd` 虚拟磁盘、`hiberfil.sys`、`pagefile.sys`
- **删除需用户确认**：聊天文件、项目代码、下载文件、桌面文件
- **安全可删**：`Temp` 目录内容、浏览器缓存子目录、包管理器缓存

## 间接释放（写进 long_term，不上卡）

- 磁盘清理 `cleanmgr`（含 Windows 更新清理）
- 存储感知：设置 > 系统 > 存储
- 重启释放 pagefile.sys 重建
