# Windows 磁盘清理安全参考指南

本指南是执行层参考。更完整的规则和访谈流程见：

- `references/windows-space-rules.md`
- `references/decision-interview.md`

核心原则：用户负责决定“还用不用、能不能迁移、是否接受关闭软件/重启”；Agent 负责把决定翻译成安全操作。

## 安全分类

### ✅ 安全清理（AI 可直接执行）

| 项 | 命令 | 说明 |
|----|------|------|
| 回收站 | `Clear-RecycleBin -Force` | 无副作用 |
| 当前用户 Temp | `Remove-Item "$env:TEMP\*" -Recurse -Force` | 可安全删除 |
| 系统 Temp | `Remove-Item "C:\Windows\Temp\*" -Recurse -Force` | 需管理员 |
| npm 缓存 | `npm cache clean --force` | 重新安装会重建 |
| pip 缓存 | `pip cache purge` | 安全 |
| uv 缓存 | `uv cache clean` | 安全 |
| Prefetch | `Remove-Item "C:\Windows\Prefetch\*" -Recurse -Force` | 需管理员 |
| 缩略图缓存 | `cleanmgr /sagerun:1` | 需预设 |

安全清理可以在用户同意“保守清理”后批量执行，但仍需记录日志并复查空间。

### ⚠️ 需用户确认

| 项 | 说明 | 风险 |
|----|------|------|
| Windows 更新缓存 | `SoftwareDistribution\Download` | 会重新下载，无害 |
| 休眠文件 | `powercfg -h off` | 关快速启动 |
| 浏览器纯缓存 | Cache / Code Cache / GPUCache | 不影响登录态，但首次打开网页会变慢 |
| 浏览器登录态数据 | Cookies / Local Storage / Login Data | 禁止自动删除 |
| WSL 虚拟磁盘压缩 | `wsl --shutdown` 后压缩 | 不删除环境，但需关闭 WSL |
| WSL 注销发行版 | `wsl --unregister <发行版>` | 删除整个 Linux 环境，默认禁止 |
| Windows.old | 设置 → 系统 → 存储 → 临时文件 | 无法回退系统 |
| 系统还原点 | `vssadmin delete shadows` | 无法还原系统 |
| Docker prune | `docker system prune` | 可能删除不用镜像/容器，需先列清单 |
| 微信/QQ/Steam/模型迁移 | 应用内设置或受控迁移 | 需要用户确认目标盘和是否保留数据 |

### 🔧 系统优化建议

| 项 | 说明 | 操作 |
|----|------|------|
| pagefile.sys | 虚拟内存，可手动设置固定大小 | 系统属性 → 性能 → 虚拟内存 |
| hiberfil.sys | 可减半或关闭 | `powercfg -h -size 40` 或 `powercfg -h off` |
| CompactOS | 系统压缩 | `compact /compactos:always` |

## 前置检查

执行清理前确认：

1. **管理员权限** — 涉及系统文件时需以管理员身份运行
2. **运行中进程** — 清理 Temp 前关闭相关程序
3. **备份** — 首次操作建议创建还原点
4. **验证** — 清理后重新扫描确认释放空间

## 禁止自动删除

- 用户文档、照片、源码、项目目录、聊天记录本体
- 浏览器 Cookies、Local Storage、密码库、扩展配置
- WSL/Docker/虚拟机 `.vhdx` 文件本体
- `WinSxS`、`System32`、`DriverStore` 内文件
- 网盘同步目录中无法确认云端状态的文件
