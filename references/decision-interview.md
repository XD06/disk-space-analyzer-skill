# 决策访谈流程

当用户想要“清理电脑空间”而不是只要一张报告时，按这个访谈流程走。不要把技术命令丢给用户；把问题翻译成用户能回答的生活/工作判断。

## 第一轮：目标和边界

先问或自行推断：

1. 用户是否只想保守清理，还是愿意做迁移/系统优化？
2. 是否接受关闭浏览器、微信、Docker、WSL 等正在运行的软件？
3. 是否接受重启？
4. 是否有可用的目标盘，例如 D/E 盘？

建议默认：

- 小白用户：只做保守清理 + 迁移建议，不改系统设置。
- 开发者用户：可加入 WSL/Docker/cache 压缩和清理，但仍逐项确认。

## 第二轮：根据扫描结果动态提问

只问命中的问题：

| 命中条件 | 问题 |
|---|---|
| C 盘小于 15% 可用且其他盘富余 | D/E 盘是否可以作为迁移目标？ |
| Downloads/Desktop 很大 | 下载/桌面里的安装包、压缩包、视频是否还需要？ |
| WeChat/QQ 数据大 | 聊天文件是否需要保留？是否可以迁移到其他盘？ |
| WSL `.vhdx` 大 | 你是否还在用 WSL？是否可以关闭 WSL 后压缩？ |
| Docker 数据大 | 你是否还在用 Docker？无用镜像/容器是否可清？ |
| Steam/Epic 大 | 游戏是否可以迁移到其他盘？ |
| hiberfil.sys 大 | 你是否使用休眠？是否在意快速启动？ |
| pagefile.sys 大 | 你是否经常运行大型游戏、剪辑、模型或虚拟机？ |
| AI 模型目录大 | 哪些模型还需要？是否可以迁移？ |

## 输出方案格式

每个方案项使用这个结构：

```json
{
  "id": "stable-action-id",
  "title": "用户可理解的动作名称",
  "bucket": "safe | recommended | deep",
  "risk": "safe | confirm | admin | manual | forbidden",
  "estimated_gb": 0.0,
  "why": "为什么它占空间",
  "user_question": "执行前需要用户回答的问题",
  "action": "Agent 将执行或指导的操作",
  "requires_admin": false,
  "requires_app_closed": ["WeChat"],
  "rollback": "能否回滚或如何恢复",
  "paths": []
}
```

## 三档方案定义

### 保守清理

不影响正常功能。允许包括：

- 用户临时目录、Windows Temp
- 回收站
- npm/pip/pnpm/yarn/uv 缓存
- 浏览器纯缓存：Cache、Code Cache、GPUCache、ShaderCache
- 明确的旧安装包、旧备份

### 推荐优化

通常安全，但需要用户确认或关闭应用：

- Windows 更新下载缓存
- WSL/Docker 压缩或 prune
- 微信/QQ/下载/桌面迁移
- Steam/Epic 库迁移
- 大型模型迁移

### 深度整理

改变系统行为或影响回滚能力：

- 关闭/缩小休眠文件
- 调整 pagefile
- 删除系统还原点
- 卸载大型软件/游戏
- 删除不再使用的开发环境

## 禁止自动处理

- 用户照片、文档、项目源码、聊天记录本体
- Cookies、Local Storage、浏览器扩展配置
- WinSxS、System32、DriverStore 内文件
- `.vhdx` 虚拟磁盘本体
- 网盘同步目录中不确定是否云端存在的文件
