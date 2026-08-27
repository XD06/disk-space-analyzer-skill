"""scan.py — 全深度、完整对账的磁盘扫描器（取代 scan_disk.ps1）

设计目标：
  1. 完整对账：已用容量 = 各分类之和 + 无法访问目录 + NTFS 开销，每一字节都有归属，
     不再出现"不可访问系统区域"这种黑箱大桶。
  2. 全深度：不限制扫描层数，任何深度的文件都计入（旧扫描器 MaxDepth=4 截断，
     曾把 96 GB 用户数据误标为系统占用）。
  3. 快：os.scandir 使用目录枚举缓存的大小（不为每个文件额外打开句柄），
     多线程扫描整个 C: 约 1 分钟（百万级文件）。
  4. 工程细节：强制 UTF-8 输出（防 PowerShell 管道乱码）、实时进度行、
     结束时打印 === SCAN COMPLETE === 标记便于轮询。

用法：
  python scan.py --drive C --out-dir "C:\\Users\\x\\C盘分析"
  python scan.py --all --out-dir <dir>              # 扫全部固定盘
  可选: --min-large-mb 100 --min-node-mb 10 --max-workers 8

输出：scan_data.json（单盘）或 <盘>_drive/scan_data.json + all_drives_scan.json（全盘）
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import queue
import subprocess
import sys
import threading
import time
from collections import defaultdict
from datetime import datetime

# ── 编码：强制 UTF-8，修复 PowerShell/管道中文乱码 ────────────
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

FILE_ATTRIBUTE_REPARSE_POINT = 0x400
GB = 1024 ** 3

# ── 分类体系：互斥、完备，每个文件恰好归入一类 ────────────────

CATEGORY_META = {
    "windows":      ("Windows 系统", "系统文件与组件存储（WinSxS 等），只能用系统工具维护"),
    "apps":         ("应用程序 (Program Files)", "应用本体，通过卸载/应用内迁移处理"),
    "programdata":  ("应用公共数据 (ProgramData)", "所有用户共享的应用数据"),
    "user_local":   ("用户 AppData\\Local", "缓存与应用数据大户，建议下钻查看具体应用"),
    "user_roaming": ("用户 AppData\\Roaming", "应用配置与数据"),
    "user_locallow":("用户 AppData\\LocalLow", "低权限应用数据"),
    "user_data":    ("用户数据 (桌面/下载/文档等)", "用户自己的文件"),
    "recycle":      ("回收站", "已删除文件的暂存，清空即释放"),
    "hibernation":  ("休眠文件 hiberfil.sys", "powercfg -h off 可关闭（会同时关闭快速启动）"),
    "pagefile":     ("页面/交换文件", "虚拟内存 pagefile.sys / swapfile.sys，系统管理"),
    "other":        ("其他", ""),
}

# 决策相关的"其中"标注（不计入对账分区，只做交叉透视）
NOTABLE_SPECS = [
    (["\\wsl\\", "\\wsl"], "WSL 虚拟磁盘目录", "wsl --compact 或导出重导入可回收空洞"),
    (["dockerdesktop", "\\.docker", "\\docker\\"], "Docker 数据", "docker system prune 清理无用镜像"),
    (["node_modules"], "node_modules 依赖", "不活跃项目可删除，npm ci 可重建"),
    (["huggingface", "\\.ollama", "\\.cache\\ollama", "comfyui", "stable-diffusion"],
     "AI 模型文件", "确认哪些模型还在用"),
    (["wechat files", "xwechat_files", "tencent files", "wxwork_files"],
     "聊天文件 (微信/QQ)", "应用内迁移到其他盘更安全"),
    ([".copilot", "\\.codex", "\\.zcode", "\\.claude", "\\.cache\\codex-runtimes"],
     "AI 助手会话/缓存", "历史会话记录，可归档旧的"),
    (["user data"], "浏览器用户数据", "含缓存与登录态，只清 Cache 子目录"),
    (["\\go\\pkg", "\\.cargo", "\\.rustup", "\\.gradle", "\\.m2", "\\.nuget"],
     "开发工具链缓存", "可清理或迁移"),
]


def classify_path(path_lower: str, root_lower: str) -> str:
    """把目录/文件路径映射到唯一分类。root_lower 形如 'c:\\'。"""
    if not path_lower.startswith(root_lower):
        return "other"
    rel = path_lower[len(root_lower):]
    top = rel.split("\\", 1)[0]
    if top == "windows":
        return "windows"
    if top in ("program files", "program files (x86)"):
        return "apps"
    if top == "programdata":
        return "programdata"
    if top == "$recycle.bin":
        return "recycle"
    if top == "users":
        parts = rel.split("\\")
        # parts: [users, 用户名, appdata, local|roaming|locallow, ...]
        if len(parts) >= 4 and parts[2] == "appdata":
            sub = parts[3]
            if sub == "local":
                return "user_local"
            if sub == "roaming":
                return "user_roaming"
            if sub == "locallow":
                return "user_locallow"
        return "user_data"
    return "other"


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def fixed_drives() -> list[str]:
    """枚举本机固定硬盘盘符。"""
    drives = []
    try:
        bitmask = ctypes.windll.kernel32.GetLogicalDrives()
        for i, letter in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ"):
            if bitmask & (1 << i):
                root = f"{letter}:\\"
                if ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root)) == 3:
                    drives.append(letter)
    except Exception:
        pass
    return drives


def query_shadow_storage() -> float | None:
    """vssadmin 查询卷影副本（系统还原点）占用，需管理员。失败返回 None。"""
    try:
        r = subprocess.run(["vssadmin", "list", "shadowstorage"],
                           capture_output=True, timeout=15)
        text = r.stdout.decode("gbk", errors="replace")
        if not text:
            return None
        total = 0.0
        found = False
        for line in text.splitlines():
            low = line.lower()
            is_used = ("已使用的卷影复制存储空间" in line
                       or "used shadow copy storage space" in low)
            if not is_used:
                continue
            num = ""
            for ch in line:
                if ch.isdigit() or ch in "., ":
                    num += ch
                elif num.strip():
                    break
            units = {"KB": 1 / GB * 1e6, "MB": 1 / GB * 1e3, "GB": 1.0,
                     "TB": 1e3, "B": 1 / GB}
            scale = 0.0
            for unit, factor in units.items():
                if unit in line.upper():
                    scale = factor
                    break
            if num.strip() and scale:
                value = float(num.replace(",", "").replace(" ", "").rstrip(".") or 0)
                total += value * scale
                found = True
        return round(total, 2) if found else None
    except Exception:
        return None


# ── 扫描器 ────────────────────────────────────────────────────

class Scanner:
    def __init__(self, drive: str, min_large_bytes: int, workers: int):
        self.drive = drive
        self.root = drive + ":\\"
        self.min_large_bytes = min_large_bytes
        self.workers = workers
        self.q: queue.Queue = queue.Queue()
        self.denied: list[str] = []
        self.error_count = 0
        self.reparse_count = 0
        self._lock = threading.Lock()
        self._counters = {"dirs": 0, "files": 0, "bytes": 0}
        self._worker_dicts: list[dict] = []
        self._worker_large: list[list] = []
        self.threads: list[threading.Thread] = []

    def scan(self) -> dict:
        """执行扫描，返回 {dirs: {path: [own_bytes, own_files]}, large_files, root_files}。"""
        for _ in range(self.workers):
            t = threading.Thread(target=self._worker, daemon=True)
            t.start()
            self.threads.append(t)

        root_files = []
        with os.scandir(self.root) as it:
            for e in it:
                try:
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                if getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT:
                    self.reparse_count += 1
                    continue
                if e.is_dir(follow_symlinks=False):
                    self.q.put(e.path)
                else:
                    root_files.append((e.path, st.st_size))

        self.q.join()
        for _ in self.threads:
            self.q.put(None)
        for t in self.threads:
            t.join(timeout=5)

        dirs: dict[str, list] = {}
        for wd in self._worker_dicts:
            dirs.update(wd)
        large_files: list[dict] = []
        for wl in self._worker_large:
            large_files.extend(wl)
        return {"dirs": dirs, "large_files": large_files, "root_files": root_files}

    def _worker(self):
        local_dirs: dict[str, list] = {}
        local_large: list[dict] = []
        root_lower = self.root.lower()
        while True:
            path = self.q.get()
            if path is None:
                self.q.task_done()
                break
            try:
                own_bytes = 0
                own_files = 0
                try:
                    it = os.scandir(path)
                except PermissionError:
                    with self._lock:
                        self.denied.append(path)
                    continue
                except OSError:
                    with self._lock:
                        self.error_count += 1
                    continue
                with it:
                    for e in it:
                        try:
                            st = e.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        if getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT:
                            continue
                        if e.is_dir(follow_symlinks=False):
                            self.q.put(e.path)
                        else:
                            own_bytes += st.st_size
                            own_files += 1
                            if st.st_size >= self.min_large_bytes:
                                name = e.name.lower()
                                cat = "other"
                                if name in ("pagefile.sys", "hiberfil.sys", "swapfile.sys"):
                                    cat = "system"
                                elif name.endswith((".vhdx", ".vhd")):
                                    cat = "wsl"
                                local_large.append({
                                    "path": e.path,
                                    "size_bytes": st.st_size,
                                    "category": cat,
                                })
                local_dirs[path] = [own_bytes, own_files]
                with self._lock:
                    self._counters["dirs"] += 1
                    self._counters["files"] += own_files
                    self._counters["bytes"] += own_bytes
            finally:
                self.q.task_done()
        self._worker_dicts.append(local_dirs)
        self._worker_large.append(local_large)

    def counters(self) -> dict:
        with self._lock:
            return dict(self._counters)


# ── 聚合与输出 ────────────────────────────────────────────────

def build_all(drive: str, result: dict, drive_info: dict, min_node_bytes: int,
              meta_extra: dict) -> dict:
    root = drive + ":\\"
    root_lower = root.lower()
    dirs = result["dirs"]

    # 子树大小：按深度倒序累加到父目录
    children: dict[str, list[str]] = defaultdict(list)
    for p in dirs:
        children[os.path.dirname(p)].append(p)
    totals = {p: dirs[p][0] for p in dirs}
    file_counts = {p: dirs[p][1] for p in dirs}
    for p in sorted(dirs, key=lambda x: -x.count("\\")):
        par = os.path.dirname(p)
        if par in totals:
            totals[par] += totals[p]
            file_counts[par] += file_counts[p]

    # ── 分类（严格分区，基于全量目录与根文件）──
    cat_bytes: dict[str, int] = defaultdict(int)
    cat_files: dict[str, int] = defaultdict(int)
    for p, (own, files) in dirs.items():
        c = classify_path(p.lower(), root_lower)
        cat_bytes[c] += own
        cat_files[c] += files
    root_files_info = []
    root_files_bytes = 0
    for fp, size in result["root_files"]:
        name = os.path.basename(fp).lower()
        if name == "hiberfil.sys":
            c = "hibernation"
        elif name in ("pagefile.sys", "swapfile.sys"):
            c = "pagefile"
        else:
            c = "other"
        cat_bytes[c] += size
        cat_files[c] += 1
        root_files_bytes += size
        if size >= 100 * 1024 * 1024:
            root_files_info.append((fp, size))

    scanned_bytes = sum(cat_bytes.values())
    used_bytes = drive_info["used_bytes"]

    categories = []
    for key, (display, note) in CATEGORY_META.items():
        b = cat_bytes.get(key, 0)
        if b <= 0:
            continue
        categories.append({
            "name": key, "display": display,
            "size_bytes": b, "size_gb": round(b / GB, 2),
            "file_count": cat_files.get(key, 0),
            "pct": round(b / used_bytes * 100, 1) if used_bytes else 0.0,
            "note": note,
        })
    categories.sort(key=lambda c: -c["size_bytes"])

    unaccounted = used_bytes - scanned_bytes
    reconciliation = {
        "used_bytes": used_bytes,
        "scanned_bytes": scanned_bytes,
        "root_files_bytes": root_files_bytes,
        "unaccounted_bytes": unaccounted,
        "unaccounted_gb": round(unaccounted / GB, 2),
        "unaccounted_pct": round(unaccounted / used_bytes * 100, 1) if used_bytes else 0.0,
        "denied_count": len(result.get("denied", [])),
        "shadow_storage_gb": meta_extra.get("shadow_storage_gb"),
        "rows": [],
    }
    for c in categories:
        reconciliation["rows"].append({
            "label": c["display"], "size_gb": c["size_gb"],
            "pct": c["pct"], "kind": "category", "note": c["note"],
        })
    if unaccounted > 0:
        reconciliation["rows"].append({
            "label": "无法访问目录 + NTFS 开销",
            "size_gb": round(unaccounted / GB, 2),
            "pct": round(unaccounted / used_bytes * 100, 1) if used_bytes else 0.0,
            "kind": "residual",
            "note": (f"{len(result.get('denied', []))} 个无权限目录（含系统还原点）"
                     " + NTFS 元数据/簇开销；管理员权限复扫可获得更准确数字"),
        })
    reconciliation["sum_check"] = (
        "ok" if abs(sum(r["size_gb"] for r in reconciliation["rows"])
                    - drive_info["used_gb"]) < 0.5 else "warn")

    # ── 树（剪枝：只保留 ≥ min_node_bytes 的节点，但大小为全深度子树总量）──
    def build_node(path: str) -> dict:
        kids = [c for c in children.get(path, [])
                if totals.get(c, 0) >= min_node_bytes]
        kid_nodes = sorted((build_node(c) for c in kids),
                           key=lambda n: -n["size_bytes"])
        return {
            "path": path,
            "size_bytes": totals.get(path, 0),
            "size_gb": round(totals.get(path, 0) / GB, 2),
            "file_count": file_counts.get(path, 0),
            "children": kid_nodes,
        }

    top_nodes = []
    for c in children.get(root, []):
        if totals.get(c, 0) >= min_node_bytes:
            top_nodes.append(build_node(c))
    top_nodes.sort(key=lambda n: -n["size_bytes"])

    # pct 相对已用容量
    def set_pct(nodes):
        for n in nodes:
            n["pct"] = round(n["size_bytes"] / used_bytes * 100, 1) if used_bytes else 0.0
            set_pct(n["children"])
    set_pct(top_nodes)

    # ── 扁平化（供旧消费者）与任意深度最大目录 ──
    flattened = []

    def flatten(nodes, depth, parent):
        for n in nodes:
            flattened.append({
                "path": n["path"], "size_gb": n["size_gb"], "depth": depth,
                "parent": parent, "pct": n["pct"],
            })
            flatten(n["children"], depth + 1, n["path"])
    flatten(top_nodes, 0, "")

    largest_dirs = sorted(
        ({"path": p, "size_gb": round(t / GB, 2),
          "depth": p[len(root):].count("\\")}
         for p, t in totals.items()),
        key=lambda d: -d["size_gb"])[:50]

    large_files = sorted(result["large_files"],
                         key=lambda f: -f["size_bytes"])[:50]
    for f in large_files:
        f["size_gb"] = round(f["size_bytes"] / GB, 2)
        f["size_mb"] = round(f["size_bytes"] / 1024 / 1024, 1)
    for fp, size in root_files_info:
        name = os.path.basename(fp).lower()
        cat = "system" if name in ("pagefile.sys", "hiberfil.sys", "swapfile.sys") else "other"
        large_files.append({"path": fp, "size_bytes": size,
                            "size_gb": round(size / GB, 2),
                            "size_mb": round(size / 1024 / 1024, 1),
                            "category": cat})
    large_files = sorted(large_files, key=lambda f: -f["size_bytes"])[:50]

    # ── "其中"标注（交叉透视，不进对账分区）──
    notable = []
    for tokens, label, note in NOTABLE_SPECS:
        matched = []
        for p in totals:
            pl = p.lower()
            if any(t in pl for t in tokens):
                matched.append(p)
        matched.sort(key=lambda p: p.count("\\"))  # 浅的优先
        kept = []
        for p in matched:
            if not any(p.startswith(k + "\\") for k in kept):
                kept.append(p)
        total = sum(totals.get(p, 0) for p in kept)
        if total >= 100 * 1024 * 1024 and kept:
            notable.append({
                "name": label, "size_gb": round(total / GB, 2),
                "count": len(kept), "paths": kept[:5], "note": note,
            })
    notable.sort(key=lambda n: -n["size_gb"])

    return {
        "meta": meta_extra["meta"],
        "drive_info": drive_info,
        "reconciliation": reconciliation,
        "categories": categories,
        "tree": top_nodes,
        "flattened": flattened,
        "largest_dirs": largest_dirs,
        "large_files": large_files,
        "notable": notable,
        "denied_dirs": result.get("denied", []),
        "recommendations": {"safe": [], "recommended": [], "archive": [], "deep": []},
    }


def get_drive_info(drive: str) -> dict:
    import shutil as _shutil
    total, _used, free = _shutil.disk_usage(drive + ":\\")
    used = total - free
    return {
        "total_bytes": total, "used_bytes": used, "free_bytes": free,
        "total_gb": round(total / GB, 2), "used_gb": round(used / GB, 2),
        "free_gb": round(free / GB, 2),
        "pct_used": round(used / total * 100, 1) if total else 0.0,
    }


def scan_drive(drive: str, out_dir, min_large_mb: int, min_node_mb: int,
               workers: int, quiet: bool = False) -> dict:
    start = time.time()
    scanner = Scanner(drive, int(min_large_mb * 1024 * 1024), workers)

    stop_flag = threading.Event()

    def progress_monitor():
        while not stop_flag.wait(2.0):
            c = scanner.counters()
            print(f"[进度] {time.time() - start:.0f}s · {c['dirs']:,} 目录 · "
                  f"{c['files']:,} 文件 · {c['bytes'] / GB:.1f} GB",
                  flush=True)

    monitor = threading.Thread(target=progress_monitor, daemon=True)
    if not quiet:
        monitor.start()

    result = scanner.scan()
    result["denied"] = scanner.denied
    stop_flag.set()

    duration = round(time.time() - start, 1)
    drive_info = get_drive_info(drive)

    shadow_gb = query_shadow_storage() if is_admin() else None

    meta = {
        "drive": drive,
        "scan_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "duration_sec": duration,
        "total_dirs": len(result["dirs"]),
        "total_files": sum(v[1] for v in result["dirs"].values()),
        "min_large_mb": min_large_mb,
        "min_node_mb": min_node_mb,
        "scanner": "python-scandir-v2",
        "workers": workers,
        "admin": is_admin(),
        "error_count": scanner.error_count,
        "denied_count": len(scanner.denied),
        "reparse_skipped": scanner.reparse_count,
    }

    data = build_all(drive, result, drive_info, int(min_node_mb * 1024 * 1024),
                     {"meta": meta, "shadow_storage_gb": shadow_gb})

    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, "scan_data.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)

    # ── 控制台摘要（agent 可直接转述给用户）──
    rec = data["reconciliation"]
    print(f"\n=== SCAN COMPLETE ({drive}:) ===")
    print(f"耗时 {duration}s · {meta['total_dirs']:,} 目录 · {meta['total_files']:,} 文件")
    print(f"对账: 已用 {drive_info['used_gb']} GB = 已归属 {rec['scanned_bytes'] / GB:.1f} GB"
          f" + 无法访问/NTFS {rec['unaccounted_gb']} GB"
          f"（无权限目录 {rec['denied_count']} 个，管理员={meta['admin']}）")
    if rec["sum_check"] != "ok":
        print("[WARN] 对账残差偏大，建议以管理员权限复扫")
    print("构成:")
    for c in data["categories"]:
        print(f"  {c['display']:<32s} {c['size_gb']:>7.1f} GB  ({c['pct']}%)")
    if data["notable"]:
        print("其中:")
        for n in data["notable"][:6]:
            print(f"  {n['name']:<32s} {n['size_gb']:>7.1f} GB  ({n['count']} 处)")
    print(f"输出: {out_path}")
    return data


def main() -> None:
    parser = argparse.ArgumentParser(description="全深度磁盘扫描器（完整对账）")
    parser.add_argument("--drive", default="C", help="盘符，如 C")
    parser.add_argument("--all", action="store_true", help="扫描全部固定硬盘")
    parser.add_argument("--out-dir", default=".", help="输出目录")
    parser.add_argument("--min-large-mb", type=int, default=100,
                        help="大文件记录阈值 MB（默认 100）")
    parser.add_argument("--min-node-mb", type=int, default=10,
                        help="树中保留节点的最小大小 MB（默认 10）")
    parser.add_argument("--max-workers", type=int,
                        default=min(16, max(4, (os.cpu_count() or 4) * 2)),
                        help="扫描线程数")
    args = parser.parse_args()

    if args.all:
        drives = fixed_drives()
        if not drives:
            print("未找到固定硬盘")
            sys.exit(1)
        print(f"将扫描 {len(drives)} 个固定盘: {', '.join(drives)}")
        all_start = time.time()
        entries = []
        tight, roomy = [], []
        for d in drives:
            sub = os.path.join(os.path.abspath(args.out_dir), f"{d}_drive")
            data = scan_drive(d, sub, args.min_large_mb, args.min_node_mb,
                              args.max_workers)
            di = data["drive_info"]
            status = ("critical" if di["pct_used"] > 90
                      else "tight" if di["pct_used"] > 80 else "ok")
            (tight if di["free_gb"] < 15 else roomy).append(d)
            entries.append({
                "drive": d,
                "scan_json": os.path.join(f"{d}_drive", "scan_data.json"),
                "free_gb": di["free_gb"], "used_gb": di["used_gb"],
                "pct_used": di["pct_used"], "status": status,
            })
        summary = {
            "meta": {
                "scan_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "duration_sec": round(time.time() - all_start, 1),
                "scanner": "python-scandir-v2",
            },
            "drives": entries,
            "pressure": {"tight_drives": tight, "roomy_drives": roomy},
        }
        out_path = os.path.join(os.path.abspath(args.out_dir), "all_drives_scan.json")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)
        print(f"\n=== ALL DRIVES COMPLETE === {len(drives)} 盘 · "
              f"{summary['meta']['duration_sec']}s · 输出: {out_path}")
    else:
        drive = args.drive.strip(":\\").upper()
        scan_drive(drive, args.out_dir, args.min_large_mb, args.min_node_mb,
                   args.max_workers)


if __name__ == "__main__":
    main()
