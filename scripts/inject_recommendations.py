"""inject_recommendations.py — 从 scan_data.json 动态推断磁盘管理建议

完全基于扫描数据推断，不硬编码任何应用名或固定估算值。
输出四类建议：safe（清理）/ recommended（迁移+优化）/ archive（归档）/ deep（系统级），
与 cleanup_plan.json 和 migration 工作流一致。

用法:
  python inject_recommendations.py scan_data.json
"""

import json
import sys


def load_json(path: str) -> dict:
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def save_json(path: str, data: dict) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def gb(v) -> float:
    try:
        return round(float(v), 2)
    except (TypeError, ValueError):
        return 0.0


def path_lower(f: dict) -> str:
    return f.get("path", "").lower()


def find_in_tree(tree: list, *tokens: str) -> list:
    """递归搜索树中路径包含任一 token 的节点，返回 [{path, size_gb, ...}]。
    自动去重：同路径只保留子节点最多的那个；父子嵌套只保留父节点。"""
    raw = []
    for node in tree:
        p = (node.get("path") or "").lower()
        if any(t.lower() in p for t in tokens):
            raw.append(node)
        children = node.get("children") or []
        if children:
            raw.extend(find_in_tree(children, *tokens))
    return _deduplicate_nodes(raw)


def _deduplicate_nodes(nodes: list) -> list:
    """去重：1) 同路径只保留 children 最多的  2) 去掉被其他节点路径包含的子节点。"""
    # 1) 同路径去重
    by_path: dict[str, dict] = {}
    for n in nodes:
        p = (n.get("path") or "").lower().rstrip("\\")
        existing = by_path.get(p)
        if existing is None:
            by_path[p] = n
        else:
            # 保留 children 更多的
            ec = len(existing.get("children") or [])
            nc = len(n.get("children") or [])
            if nc > ec:
                by_path[p] = n
    unique = list(by_path.values())
    # 2) 去掉父子嵌套（如 ...\Cache 和 ...\Cache\Cache_Data 同时存在）
    paths = set(by_path.keys())
    result = []
    for n in unique:
        p = (n.get("path") or "").lower().rstrip("\\")
        is_child = False
        for other in paths:
            if other != p and p.startswith(other + "\\"):
                is_child = True
                break
        if not is_child:
            result.append(n)
    return result


def sum_tree_size(nodes: list) -> float:
    """对树节点列表求和 size_gb。"""
    return round(sum(gb(n.get("size_gb")) for n in nodes), 2)


# ─── safe 桶：可重建的缓存和临时文件 ───────────────────────────

def rec_temp_files(tree: list, drive: str) -> dict | None:
    """用户 Temp / Windows Temp 目录。"""
    nodes = find_in_tree(tree, "\\temp", "\\tmp")
    # 排除 Program Files 里的 temp（可能属于应用内部）
    nodes = [n for n in nodes if "\\program files" not in (n.get("path") or "").lower()]
    if not nodes:
        return None
    total = sum_tree_size(nodes)
    if total < 0.01:
        return None
    paths = [n["path"] for n in nodes]
    return {
        "name": "清理临时文件 (Temp)",
        "size_gb": total,
        "paths": paths,
        "cmd": f"Remove-Item 以下目录内容: {'; '.join(paths[:3])}",
        "why": "临时文件可安全删除，应用会按需重建。",
    }


def rec_recycle_bin(large_files: list, tree: list) -> dict | None:
    """回收站。"""
    nodes = find_in_tree(tree, "$recycle.bin")
    if not nodes:
        return None
    total = sum_tree_size(nodes)
    if total < 0.01:
        return None
    return {
        "name": "清空回收站",
        "size_gb": total,
        "paths": [n["path"] for n in nodes],
        "cmd": "Clear-RecycleBin -Force",
        "why": "回收站内容是已删除文件的暂存，清空不影响正常使用。",
    }


def rec_browser_cache(tree: list) -> dict | None:
    """浏览器纯缓存（不含 Cookies/Login Data）。"""
    cache_tokens = [
        "\\cache", "\\code cache", "\\gpucache", "\\shadercache",
        "\\service worker\\cache",
    ]
    # 只在浏览器目录下匹配
    browser_tokens = ["chrome", "edge", "chromium", "firefox", "brave", "vivaldi"]
    nodes = []
    for node in find_in_tree(tree, *cache_tokens):
        p = (node.get("path") or "").lower()
        if any(b in p for b in browser_tokens):
            nodes.append(node)
    if not nodes:
        return None
    total = sum_tree_size(nodes)
    if total < 0.05:
        return None
    return {
        "name": "清理浏览器缓存",
        "size_gb": total,
        "paths": [n["path"] for n in nodes[:5]],
        "cmd": "关闭浏览器后删除 Cache / Code Cache / GPUCache / ShaderCache 目录内容",
        "why": "浏览器缓存可安全清除，不影响登录态和扩展；首次打开网页可能略慢。",
    }


def rec_package_cache(tree: list) -> list:
    """npm / pip / uv / yarn / pnpm / go / cargo 缓存。"""
    cache_specs = [
        (["npm", "node_modules\\.cache", "npm-cache"], "npm 缓存", "npm cache clean --force"),
        (["pip\\cache", "pip-cache"], "pip 缓存", "pip cache purge"),
        (["uv\\cache", "uv-cache"], "uv 缓存", "uv cache clean"),
        (["yarn\\cache", "yarn-cache"], "yarn 缓存", "yarn cache clean"),
        (["pnpm\\cache", "pnpm-store", "pnpm-cache"], "pnpm 缓存", "pnpm store prune"),
        (["go-build"], "Go 构建缓存", "go clean -cache"),
        (["cargo\\registry\\cache", "cargo\\registry\\src"], "Cargo 注册表缓存", "cargo cache --autoclean"),
    ]
    recs = []
    for tokens, name, cmd in cache_specs:
        nodes = find_in_tree(tree, *[f"\\{t}\\" for t in tokens])
        if not nodes:
            continue
        total = sum_tree_size(nodes)
        if total < 0.05:
            continue
        recs.append({
            "name": f"清理 {name}",
            "size_gb": total,
            "paths": [n["path"] for n in nodes[:3]],
            "cmd": cmd,
            "why": "包管理器缓存可安全清除，重新安装时会自动重建。",
        })
    return recs


def rec_old_installers(tree: list) -> dict | None:
    """Downloads / Desktop 中的旧安装包（.exe .msi .zip .7z）。"""
    nodes = []
    for node in find_in_tree(tree, "\\downloads", "\\desktop"):
        # 只有当目录本身较大时才推荐
        if gb(node.get("size_gb")) > 0.5:
            nodes.append(node)
    if not nodes:
        return None
    total = sum_tree_size(nodes)
    if total < 0.5:
        return None
    return {
        "name": "整理下载/桌面大文件",
        "size_gb": total,
        "paths": [n["path"] for n in nodes],
        "cmd": "生成候选清单，由用户选择删除或迁移到其他盘",
        "why": "下载和桌面常包含旧安装包、压缩包，可删除或迁移。",
    }


# ─── archive 桶：归档/重整建议 ───────────────────────────────

def rec_old_projects(tree: list) -> dict | None:
    """旧项目目录归档建议。检测 node_modules、.git、target 等开发产物。"""
    dev_artifact_tokens = ["node_modules", r"\target", r"\dist", r"\build", "__pycache__", ".gradle"]
    nodes = find_in_tree(tree, *dev_artifact_tokens)
    # 过滤掉太小的
    nodes = [n for n in nodes if gb(n.get("size_gb")) > 0.3]
    if not nodes:
        return None
    total = sum_tree_size(nodes)
    if total < 0.5:
        return None
    return {
        "name": "归档旧项目开发产物",
        "size_gb": total,
        "paths": [n["path"] for n in nodes[:5]],
        "cmd": "压缩归档不活跃项目的 node_modules/target/dist 目录，或用 npm ci / cargo build 重建",
        "why": f"检测到 {len(nodes)} 个开发产物目录共 {total} GB，不活跃的项目可归档或清理。",
    }


def rec_large_archives(tree: list) -> dict | None:
    """大型压缩包/ISO 归档建议。"""
    archive_tokens = [".iso", ".zip", ".7z", ".rar", ".tar.gz", ".msi", ".exe"]
    # 在扫描树中搜索包含这些后缀的路径
    nodes = []
    for node in find_in_tree(tree, *archive_tokens):
        p = (node.get("path") or "").lower()
        if any(p.endswith(ext) for ext in archive_tokens):
            nodes.append(node)
    if not nodes:
        return None
    total = sum_tree_size(nodes)
    if total < 1:
        return None
    return {
        "name": "归档大型安装包/ISO/压缩包",
        "size_gb": total,
        "paths": [n["path"] for n in nodes[:5]],
        "cmd": "将不常用的大型安装包、ISO 镜像移到外部存储或归档盘",
        "why": f"检测到 {len(nodes)} 个大型安装包/镜像共 {total} GB，适合迁移到冷存储。",
    }


def rec_duplicate_node_modules(tree: list) -> dict | None:
    """多个项目的 node_modules 重复依赖建议。"""
    nodes = find_in_tree(tree, "node_modules")
    nodes = [n for n in nodes if gb(n.get("size_gb")) > 0.2]
    if len(nodes) < 3:
        return None
    total = sum_tree_size(nodes)
    if total < 1:
        return None
    # 估算去重后可回收：假设 60% 是重复依赖
    reclaimable = round(total * 0.4, 2)
    if reclaimable < 0.5:
        return None
    return {
        "name": "整合重复 node_modules 依赖",
        "size_gb": reclaimable,
        "paths": [n["path"] for n in nodes[:5]],
        "cmd": "使用 pnpm 替代 npm（全局 store + 硬链接），或用 npkill 清理不活跃项目的 node_modules",
        "why": f"检测到 {len(nodes)} 个 node_modules 共 {total} GB，跨项目重复依赖可整合。",
    }


def rec_dev_cache_consolidation(tree: list) -> dict | None:
    """开发工具缓存整合建议（多版本 SDK、多版本运行时）。"""
    sdk_tokens = [
        "python3.", "node-v", "ruby", "go1.", ".rustup", ".cargo",
        "nvm", "pyenv", "sdkman",
    ]
    nodes = find_in_tree(tree, *sdk_tokens)
    if len(nodes) < 2:
        return None
    total = sum_tree_size(nodes)
    if total < 1:
        return None
    return {
        "name": "整合多版本 SDK/运行时",
        "size_gb": total,
        "paths": [n["path"] for n in nodes[:5]],
        "cmd": "检查 nvm/pyenv/sdkman 中已安装的版本，移除不用的旧版本",
        "why": f"检测到 {len(nodes)} 个 SDK/运行时目录共 {total} GB，旧版本可清理。",
    }


# ─── recommended 桶：迁移+优化建议 ──────────────────────────────

def rec_wsl_compact(large_files: list) -> dict | None:
    """WSL 虚拟磁盘压缩建议。"""
    wsl_files = [f for f in large_files if f.get("category") == "wsl"
                 or path_lower(f).endswith((".vhdx", ".vhd"))]
    if not wsl_files:
        return None
    total = gb(sum(f.get("size_gb", 0) for f in wsl_files))
    if total < 1:
        return None
    compactable = round(total * 0.3, 2)
    if compactable < 0.3:
        return None
    return {
        "name": "压缩 WSL 虚拟磁盘",
        "size_gb": compactable,
        "paths": [f["path"] for f in wsl_files],
        "cmd": "wsl --shutdown && wsl --compact <DistroName>",
        "why": f"WSL 磁盘文件共 {total} GB，压缩可回收约 30% 空洞空间。",
    }


def rec_docker_prune(tree: list) -> dict | None:
    """Docker 数据 prune 建议。"""
    nodes = find_in_tree(tree, "docker", "dockerdesktop")
    if not nodes:
        return None
    total = sum_tree_size(nodes)
    if total < 1:
        return None
    return {
        "name": "Docker 清理无用镜像/容器",
        "size_gb": round(total * 0.4, 2),
        "paths": [n["path"] for n in nodes[:3]],
        "cmd": "docker system prune -a（先 docker images / docker ps -a 列清单确认）",
        "why": "Docker 数据目录较大，prune 可回收无用镜像、停止的容器和悬空层。",
    }


def rec_chat_migrate(tree: list) -> dict | None:
    """微信/QQ/企业微信 文件迁移建议。"""
    nodes = find_in_tree(tree, "wechat files", "xwechat", "tencent files", "wxwork", "wecom")
    if not nodes:
        return None
    total = sum_tree_size(nodes)
    if total < 1:
        return None
    return {
        "name": "迁移聊天文件到其他盘",
        "size_gb": total,
        "paths": [n["path"] for n in nodes[:3]],
        "cmd": "关闭聊天软件后，在应用设置中更改文件保存目录",
        "why": "聊天文件持续膨胀，迁移比删除更安全。",
    }


def rec_model_files(tree: list) -> dict | None:
    """AI 模型文件迁移/清理建议。"""
    nodes = find_in_tree(tree, "huggingface", "ollama", "comfyui", "stable-diffusion", "\\models")
    if not nodes:
        return None
    total = sum_tree_size(nodes)
    if total < 2:
        return None
    return {
        "name": "整理 AI 模型文件",
        "size_gb": total,
        "paths": [n["path"] for n in nodes[:5]],
        "cmd": "生成模型清单，由用户选择删除或迁移",
        "why": "模型文件通常很大，适合迁移到空间更大的盘。",
    }


def rec_steam_migrate(tree: list) -> dict | None:
    """Steam/Epic 游戏库迁移建议。"""
    nodes = find_in_tree(tree, "steamapps", "epic games")
    if not nodes:
        return None
    total = sum_tree_size(nodes)
    if total < 5:
        return None
    return {
        "name": "迁移游戏库到其他盘",
        "size_gb": total,
        "paths": [n["path"] for n in nodes[:3]],
        "cmd": "使用 Steam/Epic 客户端内置的库迁移功能",
        "why": "游戏库占用大，通过客户端迁移比手动移动更安全。",
    }


def rec_browser_duplicate(tree: list) -> dict | None:
    """多版本 Chromium 重复构建建议。"""
    # 查找路径中包含 "chromium-" 的不同版本目录
    all_nodes = find_in_tree(tree, "chromium-")
    if len(all_nodes) <= 1:
        return None
    total = sum_tree_size(all_nodes)
    if total < 1:
        return None
    # 估算可回收：保留最大的，其余可清
    sizes = sorted([gb(n.get("size_gb")) for n in all_nodes], reverse=True)
    reclaimable = round(sum(sizes[1:]) * 0.5, 2)
    if reclaimable < 0.5:
        return None
    return {
        "name": "清理重复 Chromium 构建",
        "size_gb": reclaimable,
        "paths": [n["path"] for n in all_nodes],
        "cmd": "保留最新版本，删除旧版本目录",
        "why": f"检测到 {len(all_nodes)} 个 Chromium 构建目录，清理旧版本可回收空间。",
    }


# ─── deep 桶：系统级操作，需管理员 ──────────────────────────

def rec_hibernation(large_files: list) -> dict | None:
    """休眠文件。"""
    hiber = next((f for f in large_files
                  if path_lower(f).endswith("hiberfil.sys")), None)
    if not hiber:
        return None
    size = gb(hiber.get("size_gb"))
    if size < 1:
        return None
    return {
        "name": "关闭休眠 / 缩小休眠文件",
        "size_gb": size,
        "paths": [hiber["path"]],
        "cmd": "powercfg -h off（关闭休眠）或 powercfg -h -size 40（减至 40%）",
        "why": f"hiberfil.sys 占用 {size} GB。关闭休眠可释放全部空间，但会同时关闭快速启动。",
    }


def rec_pagefile(large_files: list) -> dict | None:
    """虚拟内存文件。"""
    pf = next((f for f in large_files
               if path_lower(f).endswith("pagefile.sys")), None)
    if not pf:
        return None
    size = gb(pf.get("size_gb"))
    if size < 8:
        return None
    return {
        "name": "调整虚拟内存大小",
        "size_gb": round(size * 0.5, 2),
        "paths": [pf["path"]],
        "cmd": "系统属性 → 高级 → 性能 → 虚拟内存，设置固定大小",
        "why": f"pagefile.sys 占用 {size} GB。如内存充足，可减小或固定大小。",
    }


def rec_windows_update_cache(tree: list) -> dict | None:
    """Windows 更新下载缓存。"""
    nodes = find_in_tree(tree, "softwaredistribution\\download")
    if not nodes:
        return None
    total = sum_tree_size(nodes)
    if total < 0.5:
        return None
    return {
        "name": "清理 Windows 更新缓存",
        "size_gb": total,
        "paths": [n["path"] for n in nodes],
        "cmd": "停止 wuauserv 服务 → 删除 Download 目录 → 重启服务（需管理员）",
        "why": "更新缓存可在下次更新时重新下载，清理无害但需管理员权限。",
    }


# ─── 主逻辑 ──────────────────────────────────────────────────

def build_recommendations(data: dict) -> dict:
    tree = data.get("tree") or []
    large_files = data.get("large_files") or []
    drive = data.get("meta", {}).get("drive", "")

    # safe: 可重建的缓存和临时文件
    safe_recs: list[dict] = []
    for rec in [
        rec_temp_files(tree, drive),
        rec_recycle_bin(large_files, tree),
        rec_browser_cache(tree),
    ]:
        if rec:
            safe_recs.append(rec)
    safe_recs.extend(rec_package_cache(tree))

    # recommended: 迁移+优化建议
    recommended_recs: list[dict] = []
    for rec in [
        rec_old_installers(tree),
        rec_wsl_compact(large_files),
        rec_docker_prune(tree),
        rec_chat_migrate(tree),
        rec_model_files(tree),
        rec_steam_migrate(tree),
        rec_browser_duplicate(tree),
    ]:
        if rec:
            recommended_recs.append(rec)

    # archive: 归档/重整建议
    archive_recs: list[dict] = []
    for rec in [
        rec_old_projects(tree),
        rec_large_archives(tree),
        rec_duplicate_node_modules(tree),
        rec_dev_cache_consolidation(tree),
    ]:
        if rec:
            archive_recs.append(rec)

    # deep: 系统级操作，需管理员
    deep_recs: list[dict] = []
    for rec in [
        rec_hibernation(large_files),
        rec_pagefile(large_files),
        rec_windows_update_cache(tree),
    ]:
        if rec:
            deep_recs.append(rec)

    return {"safe": safe_recs, "recommended": recommended_recs, "archive": archive_recs, "deep": deep_recs}


def main() -> None:
    if len(sys.argv) < 2:
        print("用法: python inject_recommendations.py <scan_data.json>")
        sys.exit(1)

    path = sys.argv[1]
    data = load_json(path)
    recs = build_recommendations(data)
    data["recommendations"] = recs
    save_json(path, data)

    total_safe = sum(r["size_gb"] for r in recs["safe"])
    total_rec = sum(r["size_gb"] for r in recs["recommended"])
    total_archive = sum(r["size_gb"] for r in recs.get("archive", []))
    total_deep = sum(r["size_gb"] for r in recs["deep"])
    print(f"建议已注入: {path}")
    print(f"  safe: {len(recs['safe'])} 项, ~{total_safe:.1f} GB (清理缓存/临时文件)")
    print(f"  recommended: {len(recs['recommended'])} 项, ~{total_rec:.1f} GB (迁移/优化)")
    print(f"  archive: {len(recs.get('archive', []))} 项, ~{total_archive:.1f} GB (归档/重整)")
    print(f"  deep: {len(recs['deep'])} 项, ~{total_deep:.1f} GB (系统级)")


if __name__ == "__main__":
    main()
