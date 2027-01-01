# -*- coding: utf-8 -*-
"""
注册表备份恢复器
================
面向 Windows 的桌面小工具：按功能分类备份 / 恢复常用注册表项。

- 界面：tkinter（Python 标准库，零第三方依赖）
- 备份与恢复：调用系统自带 reg.exe 的 export / import 命令
- 备份位置：程序根目录下的 backups 文件夹
"""

from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path

try:
    import winreg
except ImportError:  # 非 Windows 环境导入时不报错
    winreg = None

import tkinter as tk
from tkinter import font as tkfont
from tkinter import messagebox, simpledialog, ttk

APP_NAME = "注册表备份恢复器"
APP_VERSION = "1.1.1"
REPO_URL = "https://github.com/Zeray-World/RegistryBackupRestorer"
APP_TITLE = f"{APP_NAME} --Zeray制作 求求star! 链接:{REPO_URL}"
PLACEHOLDER_TEXT = "搜索功能名称或标签…"

# ============================================================ 路径与命令封装


def get_app_dir() -> Path:
    """程序根目录（兼容源码运行与 PyInstaller 打包后运行）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


APP_DIR = get_app_dir()
BACKUP_ROOT = APP_DIR / "backups"
TAGS_FILE = BACKUP_ROOT / "tags.json"
FINE_TUNE_FILE = BACKUP_ROOT / "fine_tune.json"


def _find_reg_exe() -> str:
    system_root = os.environ.get("SystemRoot") or os.environ.get("windir") or r"C:\Windows"
    candidate = Path(system_root) / "System32" / "reg.exe"
    if candidate.exists():
        return str(candidate)
    return shutil.which("reg") or "reg"


REG_EXE = _find_reg_exe()
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _decode_bytes(data: bytes) -> str:
    if not data:
        return ""
    for enc in ("utf-8", "gbk", "mbcs"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def run_cmd(args, timeout=120):
    """执行外部命令（不弹黑框），返回 (returncode, stdout, stderr)。"""
    kwargs = {}
    if os.name == "nt":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
        kwargs["startupinfo"] = si
        kwargs["creationflags"] = CREATE_NO_WINDOW
    try:
        proc = subprocess.run(args, capture_output=True, timeout=timeout, **kwargs)
        return proc.returncode, _decode_bytes(proc.stdout), _decode_bytes(proc.stderr)
    except FileNotFoundError:
        return -1, "", f"找不到命令：{args[0]}"
    except subprocess.TimeoutExpired:
        return -2, "", "命令执行超时"
    except Exception as exc:  # 极端环境下的兜底
        return -3, "", str(exc)


def run_reg(args, timeout=120):
    return run_cmd([REG_EXE] + args, timeout=timeout)


# ============================================================ 分类配置
# 每个分类说明：
#   name            卡片与详情页标题
#   summary         卡片上的一句话简介
#   description     详情页「有什么用」介绍
#   default_tags    程序内置的默认标签
#   keys            需要备份的注册表项（replace=True 表示恢复前先删除该项再导入，实现“原样恢复”）
#   restart_explorer 恢复后是否需要重启资源管理器才能生效

CATEGORIES = [
    {
        "id": "desktop_icons",
        "name": "桌面图标布局",
        "icon": "🖥",
        "summary": "保存桌面图标的位置排列，防止被 Windows 乱排顺序",
        "description": (
            "此备份用来保存你的桌面图标位置。当移动快捷方式、调整分辨率或其它原因被 Windows 自动乱排顺序、"
            "搞乱图标布局时，可以靠此备份一键恢复到备份时的排列。\n"
            "恢复后如果没有立刻生效，可点击右上角「重启资源管理器」，或注销重新登录一次。"
        ),
        "default_tags": ["桌面", "图标", "快捷方式", "排列"],
        "keys": [
            {"path": r"HKCU\Software\Microsoft\Windows\Shell\Bags\1\Desktop", "replace": True},
        ],
        "restart_explorer": True,
    },
    {
        "id": "taskbar",
        "name": "任务栏布局",
        "icon": "📌",
        "summary": "保存任务栏固定应用、位置与大小、通知区域布局",
        "description": (
            "此备份用来保存任务栏上固定的应用、任务栏的位置与大小，以及通知区域的图标布局。"
            "任务栏被重置、固定图标丢失或位置错乱时，可以靠此备份恢复。\n"
            "恢复后一般需要重启资源管理器或注销重新登录才会生效。"
        ),
        "default_tags": ["任务栏", "固定应用", "托盘", "布局"],
        "keys": [
            {"path": r"HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\StuckRects3", "replace": True},
            {"path": r"HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Taskband", "replace": True},
            {"path": r"HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Streams\Desktop", "replace": True},
        ],
        "restart_explorer": True,
    },
    {
        "id": "start_menu",
        "name": "开始菜单",
        "icon": "📋",
        "summary": "保存开始菜单里固定的磁贴与应用布局",
        "description": (
            "此备份用来保存开始菜单里固定的磁贴和应用布局。"
            "开始菜单被重置、磁贴丢失或被软件改乱时，可以靠此备份恢复。"
        ),
        "default_tags": ["开始菜单", "磁贴", "固定", "布局"],
        "keys": [
            {"path": r"HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\StartPage2", "replace": True},
        ],
        "restart_explorer": True,
    },
    {
        "id": "explorer",
        "name": "资源管理器设置",
        "icon": "📁",
        "summary": "保存隐藏文件、文件扩展名、打开方式等常用选项",
        "description": (
            "此备份用来保存文件资源管理器的常用选项，例如是否显示隐藏文件、是否显示已知文件扩展名、"
            "文件夹选项等。装完软件或误操作把设置改乱后，可以靠此备份恢复。\n"
            "恢复后如未立即生效，可重启资源管理器或注销重新登录。"
        ),
        "default_tags": ["资源管理器", "隐藏文件", "扩展名", "文件夹选项"],
        "keys": [
            {"path": r"HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced", "replace": False},
        ],
        "restart_explorer": True,
    },
    {
        "id": "folder_views",
        "name": "文件夹视图与窗口",
        "icon": "🗂",
        "summary": "保存每个文件夹的显示方式、排序与窗口大小位置",
        "description": (
            "此备份用来保存每个文件夹的视图方式（图标 / 详细信息）、排序与分组，以及窗口大小和位置。"
            "避免每次打开文件夹都要重新调一遍，被改乱时可以靠此备份恢复。"
        ),
        "default_tags": ["文件夹", "视图", "窗口", "排序"],
        "keys": [
            {"path": r"HKCU\Software\Microsoft\Windows\Shell\Bags", "replace": True},
            {"path": r"HKCU\Software\Microsoft\Windows\Shell\BagMRU", "replace": True},
        ],
        "restart_explorer": True,
    },
    {
        "id": "context_menu",
        "name": "右键菜单",
        "icon": "🖱",
        "summary": "保存文件、文件夹和桌面右键菜单里的扩展项",
        "description": (
            "此备份用来保存文件、文件夹和桌面右键菜单里的扩展项（例如各种软件添加的右键入口）。"
            "右键菜单被软件改乱、变卡或消失时，可以靠此备份恢复。"
        ),
        "default_tags": ["右键", "菜单", "右键菜单"],
        "keys": [],
        # 微调备份：可按右键菜单扩展项（注册表子项）逐项勾选要备份的内容
        "tunable": [
            {"root": r"HKCU\Software\Classes\*\shellex\ContextMenuHandlers", "title": "文件(*)"},
            {"root": r"HKCU\Software\Classes\AllFilesystemObjects\shellex\ContextMenuHandlers", "title": "所有文件系统对象"},
            {"root": r"HKCU\Software\Classes\Directory\shellex\ContextMenuHandlers", "title": "文件夹"},
            {"root": r"HKCU\Software\Classes\Directory\Background\shellex\ContextMenuHandlers", "title": "文件夹空白处"},
            {"root": r"HKCU\Software\Classes\Folder\shellex\ContextMenuHandlers", "title": "文件夹(通用)"},
        ],
        "restart_explorer": True,
    },
    {
        "id": "startup",
        "name": "开机启动项",
        "icon": "🚀",
        "summary": "保存当前用户的开机自启动程序列表",
        "description": (
            "此备份用来保存当前用户的开机自启动程序列表（注册表 Run / RunOnce）。"
            "误删启动项，或软件偷偷添加启动项后想还原时，可以靠此备份恢复。"
        ),
        "default_tags": ["开机启动", "自启动", "启动项", "Run"],
        "keys": [
            {"path": r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run", "replace": True},
            {"path": r"HKCU\Software\Microsoft\Windows\CurrentVersion\RunOnce", "replace": True},
            {"path": r"HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run", "replace": True},
        ],
        "restart_explorer": False,
    },
    {
        "id": "theme",
        "name": "壁纸与主题",
        "icon": "🎨",
        "summary": "保存当前桌面壁纸、主题配色与窗口外观",
        "description": (
            "此备份用来保存当前的桌面壁纸、主题配色和窗口外观设置。"
            "壁纸被换掉、主题被软件重置时，可以靠此备份恢复。"
        ),
        "default_tags": ["壁纸", "主题", "配色", "外观"],
        "keys": [
            {"path": r"HKCU\Software\Microsoft\Windows\CurrentVersion\Themes", "replace": False},
            {"path": r"HKCU\Control Panel\Desktop", "replace": False},
            {"path": r"HKCU\Software\Microsoft\Windows\DWM", "replace": False},
        ],
        "restart_explorer": False,
    },
    {
        "id": "file_assoc",
        "name": "文件关联与默认程序",
        "icon": "🔗",
        "summary": "保存每种文件默认用哪个程序打开",
        "description": (
            "此备份用来保存每种文件扩展名默认用哪个程序打开（例如 .txt 用记事本、.mp4 用播放器）。"
            "默认程序被软件抢走或关联坏了，可以靠此备份恢复原来的打开方式。\n"
            "恢复后如未立即生效，注销或重启一次即可。"
        ),
        "default_tags": ["文件关联", "默认程序", "打开方式", "扩展名"],
        "keys": [],
        # 微调备份：可按文件扩展名 / 协议（http、https 等）逐项勾选要备份的内容
        "tunable": [
            {"root": r"HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts", "title": "文件扩展名"},
            {"root": r"HKCU\Software\Microsoft\Windows\Shell\Associations\UrlAssociations", "title": "协议（http / https 等）"},
        ],
        "restart_explorer": False,
    },
    {
        "id": "network",
        "name": "网络与代理设置",
        "icon": "🌐",
        "summary": "保存系统代理、连接与 Internet 设置",
        "description": (
            "此备份用来保存当前用户的系统代理、连接与 Internet 设置。"
            "代理被软件改乱导致打不开网页时，可以靠此备份恢复。"
        ),
        "default_tags": ["网络", "代理", "Internet", "连接"],
        "keys": [
            {"path": r"HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings", "replace": False},
        ],
        "restart_explorer": False,
    },
    {
        "id": "input",
        "name": "鼠标与键盘",
        "icon": "⌨",
        "summary": "保存鼠标指针速度、滚轮与键盘重复速率等设置",
        "description": (
            "此备份用来保存鼠标指针速度、双击速度、滚轮滚动行数，以及键盘重复延迟与速率等输入设置。"
        ),
        "default_tags": ["鼠标", "键盘", "指针", "输入"],
        "keys": [
            {"path": r"HKCU\Control Panel\Mouse", "replace": False},
            {"path": r"HKCU\Control Panel\Keyboard", "replace": False},
        ],
        "restart_explorer": False,
    },
    {
        "id": "window_colors",
        "name": "窗口颜色与外观",
        "icon": "🪟",
        "summary": "保存窗口配色、边框与文字大小等外观设置",
        "description": (
            "此备份用来保存窗口颜色、标题栏、边框宽度以及系统文字大小等外观设置（「颜色」与「窗口度量」）。"
            "窗口外观被软件改乱时可以靠此备份恢复。\n"
            "部分设置恢复后需要注销重新登录才会生效。"
        ),
        "default_tags": ["窗口颜色", "外观", "边框", "文字大小"],
        "keys": [
            {"path": r"HKCU\Control Panel\Colors", "replace": False},
            {"path": r"HKCU\Control Panel\Desktop\WindowMetrics", "replace": False},
        ],
        "restart_explorer": False,
    },
    {
        "id": "locale",
        "name": "区域与时间格式",
        "icon": "🕒",
        "summary": "保存日期时间格式、数字与货币格式等区域设置",
        "description": (
            "此备份用来保存日期、时间、数字、货币的显示格式以及一周起始日等区域设置。"
            "格式被软件改乱后，可以靠此备份恢复。"
        ),
        "default_tags": ["区域", "日期", "时间", "格式"],
        "keys": [
            {"path": r"HKCU\Control Panel\International", "replace": False},
        ],
        "restart_explorer": False,
    },
    {
        "id": "sounds",
        "name": "系统声音方案",
        "icon": "🔔",
        "summary": "保存系统各事件的提示音与声音方案",
        "description": (
            "此备份用来保存系统各事件（通知、错误、启动等）的提示音和声音方案。"
            "提示音被改掉或被静音后，可以靠此备份恢复。"
        ),
        "default_tags": ["声音", "提示音", "音效", "方案"],
        "keys": [
            {"path": r"HKCU\AppEvents\Schemes", "replace": False},
        ],
        "restart_explorer": False,
    },
    {
        "id": "privacy",
        "name": "隐私权限设置",
        "icon": "🛡",
        "summary": "保存摄像头、麦克风、定位等应用权限开关",
        "description": (
            "此备份用来保存当前用户的隐私权限开关，例如摄像头、麦克风、定位、通知、联系人等应用访问权限。"
            "权限被软件或系统更新重置后，可以靠此备份恢复。"
        ),
        "default_tags": ["隐私", "权限", "摄像头", "麦克风", "定位"],
        "keys": [
            {"path": r"HKCU\Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore", "replace": False},
        ],
        "restart_explorer": False,
    },
]

# 卡片图标配色（主色, 浅底色），循环分配
ACCENT_PAIRS = [
    ("#3B6FF6", "#EAF1FF"),
    ("#16A34A", "#E7F7EC"),
    ("#D97706", "#FFF4E0"),
    ("#7C3AED", "#F1EAFE"),
    ("#DB2777", "#FDEBF3"),
    ("#0891B2", "#E3F6FB"),
    ("#EA580C", "#FFEFE4"),
    ("#4F46E5", "#ECECFE"),
    ("#0D9488", "#E2F7F4"),
    ("#DC2626", "#FDECEC"),
    ("#65A30D", "#F0F9E0"),
]
for _i, _cat in enumerate(CATEGORIES):
    _accent, _soft = ACCENT_PAIRS[_i % len(ACCENT_PAIRS)]
    _cat["accent"] = _accent
    _cat["soft"] = _soft

CATEGORY_MAP = {c["id"]: c for c in CATEGORIES}


# ============================================================ 备份 / 恢复逻辑


class BackupError(Exception):
    pass


class RestoreError(Exception):
    pass


REG_HEADER = "Windows Registry Editor Version 5.00"


def _safe_dirname(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", name).strip()
    return cleaned or "category"


def get_category_dir(cat: dict) -> Path:
    return BACKUP_ROOT / _safe_dirname(cat["name"])


def _fmt_ts(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def _human_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1024 / 1024:.2f} MB"


# ------------------------------------------------------------ 微调备份（逐项勾选要备份的子项）


def load_fine_tune() -> dict:
    if not FINE_TUNE_FILE.exists():
        return {}
    try:
        data = json.loads(FINE_TUNE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_fine_tune(data: dict) -> None:
    BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
    FINE_TUNE_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def get_saved_fine_tune(cat_id: str):
    """返回已保存的微调勾选列表；从未保存过则返回 None（表示默认全选）。"""
    data = load_fine_tune()
    if cat_id in data and isinstance(data[cat_id], list):
        return [str(x) for x in data[cat_id]]
    return None


def set_saved_fine_tune(cat_id: str, selection: list) -> None:
    data = load_fine_tune()
    data[cat_id] = list(selection)
    save_fine_tune(data)


def _enum_subkeys(full_key_path: str) -> list:
    """列出注册表某个项下的全部子项名称（按名称排序）。"""
    if winreg is None or os.name != "nt":
        return []
    hive_name, _, sub = full_key_path.partition("\\")
    hives = {
        "HKCU": winreg.HKEY_CURRENT_USER,
        "HKLM": winreg.HKEY_LOCAL_MACHINE,
        "HKCR": winreg.HKEY_CLASSES_ROOT,
        "HKU": winreg.HKEY_USERS,
        "HKCC": winreg.HKEY_CURRENT_CONFIG,
    }
    hive = hives.get(hive_name.upper())
    if hive is None or not sub:
        return []
    try:
        with winreg.OpenKey(hive, sub, 0, winreg.KEY_READ) as key:
            names = []
            idx = 0
            while True:
                try:
                    names.append(winreg.EnumKey(key, idx))
                except OSError:
                    break
                idx += 1
        names.sort(key=lambda s: s.lower())
        return names
    except Exception:
        return []


def list_tunable_items(cat: dict) -> list:
    """返回该分类可微调的全部子项：[{path, label, group, exists}]。"""
    items = []
    seen = set()
    for root_cfg in cat.get("tunable") or []:
        root = root_cfg["root"]
        title = root_cfg.get("title", "")
        for sub in _enum_subkeys(root):
            path = root + "\\" + sub
            items.append({"path": path, "label": sub, "group": title, "exists": True})
            seen.add(path)
    # 已保存但当前系统里不存在的项也列出来，避免设置被悄悄丢掉
    extra = []
    for p in get_saved_fine_tune(cat["id"]) or []:
        if p not in seen:
            extra.append(
                {"path": p, "label": p.rsplit("\\", 1)[-1], "group": "已保存项", "exists": False}
            )
    extra.sort(key=lambda it: it["label"].lower())
    items.extend(extra)
    return items


def resolve_backup_keys(cat: dict, selection=None, use_saved: bool = True) -> list:
    """计算一次备份实际要导出的注册表项列表（微调分类按勾选内容解析）。"""
    tun = cat.get("tunable")
    if not tun:
        return list(cat.get("keys") or [])
    if selection is None:
        saved = get_saved_fine_tune(cat["id"]) if use_saved else None
        if saved is not None:
            selection = saved
        else:
            selection = [it["path"] for it in list_tunable_items(cat) if it.get("exists", True)]
    chosen_set = set(selection)
    ordered = [it["path"] for it in list_tunable_items(cat) if it["path"] in chosen_set]
    return [{"path": p, "replace": True} for p in ordered]


def _decode_reg(raw: bytes) -> str:
    """解析 .reg 文件字节（reg export 默认输出 UTF-16LE 带 BOM，也兼容 UTF-8 / GBK）。"""
    if raw.startswith(b"\xff\xfe"):
        return raw[2:].decode("utf-16-le", errors="replace")
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", errors="replace")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace")
    if b"\x00" in raw[:64]:
        try:
            return raw.decode("utf-16-le")
        except UnicodeDecodeError:
            pass
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("gbk", errors="replace")


def _extract_reg_body(text: str) -> str:
    """去掉 .reg 文件头，返回注册表项段落正文。"""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    while lines and lines[0].strip() == "":
        lines.pop(0)
    if lines and lines[0].strip().lower().startswith("windows registry editor"):
        lines = lines[1:]
    return "\n".join(lines).strip()


def _meta_path(reg_file: Path) -> Path:
    return reg_file.with_suffix(".json")


def load_backup_meta(reg_file: Path) -> dict:
    mp = _meta_path(reg_file)
    if mp.exists():
        try:
            data = json.loads(mp.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}
    return {}


def list_backups(cat: dict) -> list:
    d = get_category_dir(cat)
    if not d.exists():
        return []
    records = []
    for f in d.glob("*.reg"):
        if not f.is_file():
            continue
        meta = load_backup_meta(f)
        try:
            st = f.stat()
        except OSError:
            continue
        records.append(
            {
                "file": f,
                "filename": f.name,
                "created_at": meta.get("created_at") or _fmt_ts(st.st_mtime),
                "size": meta.get("size") or st.st_size,
                "included_keys": meta.get("included_keys") or [],
                "skipped_keys": meta.get("skipped_keys") or [],
                "note": meta.get("note", ""),
                "name": meta.get("name", "") or "",
                "has_meta": bool(meta),
            }
        )
    records.sort(key=lambda r: (r["created_at"], r["filename"]), reverse=True)
    return records


def create_backup(cat: dict, note: str = "", name: str = "", keys=None, allow_missing=False):
    """导出指定（或微调解析出的）注册表项，合并写入 backups/<分类>/<时间>.reg。

    allow_missing=True 仅用于恢复前自动备份：已确认不存在的键记入 missing_keys 而非失败；
    其它导出失败（如权限不足、现存键无法导出）仍记入 skipped_keys。所有待备份键均不存在时返回 None。
    """
    key_entries = list(keys) if keys is not None else resolve_backup_keys(cat)
    if not key_entries:
        raise BackupError("没有可备份的项目：请先在「微调备份」中至少勾选一项。")
    d = get_category_dir(cat)
    d.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    base = stamp
    idx = 2
    while (d / f"{base}.reg").exists():
        base = f"{stamp}_{idx}"
        idx += 1
    out_file = d / f"{base}.reg"

    sections = []
    included = []
    skipped = []
    missing = []
    replace_list = []

    with tempfile.TemporaryDirectory(prefix="regbackup_") as td:
        for i, entry in enumerate(key_entries):
            if isinstance(entry, dict):
                key_path = entry["path"]
                replace_flag = bool(entry.get("replace"))
            else:
                key_path = entry
                replace_flag = False
            tmp_export = os.path.join(td, f"export_{i}.reg")
            code, out, err = run_reg(["export", key_path, tmp_export, "/y"], timeout=60)
            if code != 0 or not os.path.exists(tmp_export):
                if allow_missing and (
                    code != 0 and _is_missing_key_error(f"{out}\n{err}")
                ):
                    missing.append(key_path)
                else:
                    skipped.append(key_path)
                continue
            try:
                text = _decode_reg(Path(tmp_export).read_bytes())
            except Exception:
                skipped.append(key_path)
                continue
            body = _extract_reg_body(text)
            if not body:
                skipped.append(key_path)
                continue
            sections.append(body.replace("\n", "\r\n"))
            included.append(key_path)
            if replace_flag:
                replace_list.append(key_path)

    if not sections:
        if allow_missing and missing and not skipped:
            return None
        raise BackupError("未找到可备份的注册表项。\n可能当前系统中不存在这些项，或没有访问权限。")

    merged = REG_HEADER + "\r\n\r\n" + "\r\n\r\n".join(sections) + "\r\n"
    # reg.exe 导出为 UTF-16LE 带 BOM，合并后的文件保持一致格式
    out_file.write_bytes(b"\xff\xfe" + merged.encode("utf-16-le"))

    created_at = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    meta = {
        "app": APP_NAME,
        "version": APP_VERSION,
        "category_id": cat["id"],
        "category_name": cat["name"],
        "created_at": created_at,
        "note": note,
        "name": (name or "").strip(),
        "size": out_file.stat().st_size,
        "included_keys": included,
        "skipped_keys": skipped,
        "missing_keys": missing,
        "replace_keys": replace_list,
    }
    _meta_path(out_file).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "file": out_file,
        "filename": out_file.name,
        "created_at": created_at,
        "size": meta["size"],
        "included_keys": included,
        "skipped_keys": skipped,
        "missing_keys": missing,
        "note": note,
        "name": meta["name"],
        "has_meta": True,
    }


def delete_backup(reg_file: Path) -> None:
    reg_file = Path(reg_file)
    mp = _meta_path(reg_file)
    if reg_file.exists():
        reg_file.unlink()
    if mp.exists():
        mp.unlink()


def is_elevated() -> bool:
    """当前进程是否已具备管理员权限。"""
    if os.name != "nt":
        return False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def restore_requires_admin(replace_keys: list, backup_file: Path) -> bool:
    """备份包含 Windows 保护的 UserChoice 项时，需要管理员权限才能删除 / 写入。"""
    if any("\\userchoice" in str(k).lower() for k in replace_keys):
        return True
    try:
        text = _decode_reg(Path(backup_file).read_bytes())
    except Exception:
        return False
    return "\\userchoice]" in text.lower()


def _is_missing_key_error(text: str) -> bool:
    """判断 reg delete 的非零返回是否仅因为目标键本来就不存在。"""
    t = (text or "").lower()
    return (
        ("unable to find" in t and "registry" in t)
        or ("not found" in t and "registry" in t)
        or ("找不到" in t and "注册表" in t)
        or ("不存在" in t and "注册表" in t)
    )


def _rollback_to_pre_restore(rollback_file, absent_keys):
    """回滚到恢复前状态：导入恢复前备份（若有），并删除恢复前不存在但可能已部分导入的键。
    返回 (ok, detail)。"""
    ok = True
    details = []
    if rollback_file and Path(rollback_file).exists():
        rcode, rout, rerr = run_reg(["import", str(rollback_file)], timeout=180)
        if rcode != 0:
            ok = False
            details.append((rerr or rout or "").strip() or f"import rc={rcode}")
    for key in absent_keys or []:
        dcode, dout, derr = run_reg(["delete", key, "/f"], timeout=60)
        if dcode != 0 and not _is_missing_key_error(f"{dout}\n{derr}"):
            ok = False
            details.append(f"删除原本不存在的键 {key} 失败：{(derr or dout or '').strip()}")
    return ok, "; ".join(details)


def run_elevated_restore_job(job_path: str) -> int:
    """由管理员权限的进程执行：删除 replace_keys → 导入备份；失败时回滚到恢复前状态。
    任一待替换键删除失败即停止，绝不继续合并导入；结果写入 job["result"]。"""
    job = json.loads(Path(job_path).read_text(encoding="utf-8"))
    logs = []
    delete_failed = False
    delete_code = -1
    for key in job.get("replace_keys", []):
        code, out, err = run_reg(["delete", key, "/f"], timeout=60)
        logs.append(f"delete {key} -> {code} {(err or out).strip()}")
        if code != 0 and not _is_missing_key_error(f"{out}\n{err}"):
            delete_failed = True
            delete_code = code
            logs.append("delete failed -> 已中止，未执行备份导入")
            break

    import_rc = -1
    if not delete_failed:
        code, out, err = run_reg(["import", job["backup"]], timeout=180)
        logs.append(f"import -> {code} {(err or out).strip()}")
        import_rc = code
    else:
        import_rc = delete_code or 1

    rollback_rc = -1
    rollback_ok = False
    rollback = job.get("rollback")
    absent_keys = job.get("absent_keys") or []
    if import_rc != 0 and (rollback or absent_keys):
        rollback_ok, rb_detail = _rollback_to_pre_restore(rollback, absent_keys)
        rollback_rc = 0 if rollback_ok else 1
        logs.append(f"rollback -> ok={rollback_ok} {rb_detail}".strip())
    result = {
        "import_rc": import_rc,
        "rollback_rc": rollback_rc,
        "rollback_ok": rollback_ok,
        "delete_failed": delete_failed,
        "log": "\n".join(logs),
    }
    try:
        Path(job["result"]).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return 0 if (import_rc == 0 and not delete_failed) else 1


def _elevated_restore(replace_keys: list, backup_file: Path, rollback_file, absent_keys=None):
    """弹出 UAC，以管理员权限完成「删除旧项 → 导入 → 失败时同进程回滚」。
    返回 (status, log_text)：status 为 ok / rolled_back / rollback_failed / failed / cancelled / timeout / launch_failed。"""
    td_path = Path(tempfile.mkdtemp(prefix="regbackup_elev_"))
    try:
        result_file = td_path / "result.json"
        job_file = td_path / "job.json"
        job = {
            "replace_keys": list(replace_keys),
            "backup": str(backup_file),
            "rollback": str(rollback_file) if rollback_file else "",
            "absent_keys": list(absent_keys or []),
            "result": str(result_file),
        }
        job_file.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
        try:
            import ctypes
            if getattr(sys, "frozen", False):
                exe = sys.executable
                params = f'--_elevated_restore "{job_file}"'
            else:
                exe = sys.executable
                params = f'"{Path(__file__).resolve()}" --_elevated_restore "{job_file}"'
            rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, str(APP_DIR), 0)
        except Exception as exc:
            return "launch_failed", f"无法请求管理员权限：{exc}"
        if not rc or rc <= 32:
            return "cancelled", "已取消管理员授权（UAC），未对注册表做任何修改。"
        deadline = time.time() + 300
        while time.time() < deadline:
            if result_file.exists():
                break
            time.sleep(0.3)
        else:
            return "timeout", "等待管理员操作超时，请确认 UAC 提示后再试。"
        try:
            data = json.loads(result_file.read_text(encoding="utf-8"))
        except Exception as exc:
            return "launch_failed", f"读取管理员执行结果失败：{exc}"
        import_rc = data.get("import_rc", -1)
        rollback_rc = data.get("rollback_rc", -1)
        delete_failed = bool(data.get("delete_failed", False))
        log_text = data.get("log", "")
        if import_rc == 0 and not delete_failed:
            return "ok", log_text
        if rollback_file or job.get("absent_keys"):
            rollback_ok = data.get("rollback_ok", rollback_rc == 0)
            if rollback_ok and rollback_rc == 0:
                return "rolled_back", log_text
            return "rollback_failed", log_text
        return "failed", log_text
    finally:
        shutil.rmtree(td_path, ignore_errors=True)


_HIVE_ALIASES = {
    "hkey_current_user": "hkcu",
    "hkey_local_machine": "hklm",
    "hkey_classes_root": "hkcr",
    "hkey_users": "hku",
    "hkey_current_config": "hkcc",
}


def _reg_section_keys(backup_file: Path) -> set:
    """读取 .reg 实际包含的顶层键路径（统一为 hkcu/hklm 等短前缀的小写形式）。"""
    found = set()
    try:
        text = _decode_reg(Path(backup_file).read_bytes())
    except Exception:
        return found
    for raw in re.findall(r"(?m)^\s*\[([^\]]+)\]\s*$", text):
        path = raw.strip()
        if path.startswith("-"):
            continue
        hive, sep, rest = path.partition("\\")
        hive_short = _HIVE_ALIASES.get(hive.lower(), hive.lower())
        found.add((hive_short + sep + rest).lower() if sep else hive_short)
    return found


def restore_backup(cat: dict, backup_file: Path):
    """把备份文件导入注册表；恢复前自动备份必须完整成功，删除失败绝不合并导入。"""
    backup_file = Path(backup_file)
    if not backup_file.exists():
        raise RestoreError(f"备份文件不存在：{backup_file}")

    try:
        head_text = _decode_reg(backup_file.read_bytes()[:512])
    except Exception as exc:
        raise RestoreError(f"读取备份文件失败：{exc}") from exc
    if "windows registry editor" not in head_text.lower():
        raise RestoreError("备份文件格式不正确（缺少 Windows Registry Editor 文件头）。")

    meta = load_backup_meta(backup_file)
    sections = _reg_section_keys(backup_file)
    included = meta.get("included_keys")
    included_set = ({str(p).lower() for p in included}
                    if isinstance(included, list) else None)

    if "replace_keys" in meta:
        candidates = [str(p) for p in (meta.get("replace_keys") or [])]
    else:
        # 缺失或损坏 JSON 时只按 .reg 里真实存在的段落匹配分类中的整键替换项
        configured = [e["path"] for e in (cat.get("keys") or [])
                      if isinstance(e, dict) and e.get("replace")]
        candidates = configured

    def _short_path(p: str) -> str:
        hive, sep, rest = p.partition("\\")
        return (_HIVE_ALIASES.get(hive.lower(), hive.lower()) + sep + rest).lower()

    replace_keys = []
    for p in candidates:
        sp = _short_path(p)
        if sections and sp not in sections:
            continue
        if included_set is not None and p.lower() not in included_set:
            continue
        replace_keys.append(p)

    # 1. 恢复前自动备份当前状态（备份范围与本次要恢复的项保持一致）。
    #    已不存在的键本身就是恢复目标，缺失不等于备份失败；只有现存键导出失败才中止。
    auto = None
    auto_keys = [{"path": p, "replace": True} for p in replace_keys] if replace_keys else None
    try:
        auto = create_backup(cat, note="恢复前自动备份", keys=auto_keys, allow_missing=bool(replace_keys))
    except Exception as exc:
        if replace_keys:
            raise RestoreError(
                f"恢复前自动备份失败，已取消恢复（未删除或修改任何当前设置）：{exc}"
            ) from exc
        auto = None

    skipped = list(auto.get("skipped_keys") or []) if isinstance(auto, dict) else []
    if replace_keys and auto is not None and (
        not isinstance(auto, dict) or not auto.get("file") or skipped
    ):
        detail = "、".join(str(p) for p in skipped)
        raise RestoreError(
            "恢复前自动备份不完整（部分现存待替换项导出失败），已取消恢复，未删除任何当前设置。"
            + (f"\n未备份成功的项：{detail}" if detail else "")
        )
    absent_before = (list(auto.get("missing_keys") or []) if isinstance(auto, dict)
                     else (list(replace_keys) if auto is None else []))

    # 2. 受 Windows 保护的 UserChoice 项无法用普通权限写入：弹 UAC 交由管理员进程一次性完成
    if restore_requires_admin(replace_keys, backup_file) and not is_elevated():
        status, log_text = _elevated_restore(
            replace_keys, backup_file, auto.get("file") if auto else None, absent_before
        )
        detail = (log_text or "").strip()
        if status == "ok":
            return auto
        if status == "cancelled":
            raise RestoreError("已取消管理员授权（UAC），未对注册表做任何修改。")
        if status == "timeout":
            raise RestoreError("等待管理员操作超时，请确认 UAC 提示后再试。")
        if status == "rolled_back":
            raise RestoreError("恢复未完成，已自动用恢复前的备份回滚到恢复前的状态。" + (f"\n{detail}" if detail else ""))
        if status == "rollback_failed":
            raise RestoreError(
                "恢复未完成且自动回滚失败，请到「备份」分页手动恢复刚才的「恢复前自动备份」。"
                + (f"\n{detail}" if detail else "")
            )
        if status == "failed":
            raise RestoreError(f"恢复失败：{detail}" if detail else "恢复失败。")
        raise RestoreError(f"无法以管理员权限执行恢复：{detail or status}")

    # 3. 删除需要整体还原的注册表项（避免旧值残留）；删除失败立即中止
    deleted_any = False
    failed_key = None
    failed_detail = ""
    for key in replace_keys:
        code, out, err = run_reg(["delete", key, "/f"], timeout=60)
        if code != 0 and not _is_missing_key_error(f"{out}\n{err}"):
            failed_key = key
            failed_detail = (err or out or "").strip() or f"返回码 {code}"
            break
        if code == 0:
            deleted_any = True

    rollback_file = auto.get("file") if auto else None
    if failed_key is not None:
        rollback_msg = ""
        if deleted_any and (rollback_file or absent_before):
            rb_ok, _rb_detail = _rollback_to_pre_restore(rollback_file, absent_before)
            rollback_msg = ("已自动用恢复前的备份回滚到恢复前的状态。" if rb_ok
                            else "自动回滚失败，请手动恢复刚才的「恢复前自动备份」。")
        raise RestoreError(
            f"删除待替换的注册表项失败，已中止恢复且未合并导入备份：{failed_key}（{failed_detail}）。"
            + (f"\n{rollback_msg}" if rollback_msg else "")
        )

    # 4. 导入备份文件
    code, out, err = run_reg(["import", str(backup_file)], timeout=120)
    if code != 0:
        detail = (err or out or "").strip() or f"返回码 {code}"
        rollback_msg = ""
        if rollback_file or absent_before:
            rb_ok, _rb_detail = _rollback_to_pre_restore(rollback_file, absent_before)
            if rb_ok:
                rollback_msg = "已自动用恢复前的备份回滚到恢复前的状态。"
            else:
                rollback_msg = "自动回滚失败，请到「备份」分页手动恢复刚才的「恢复前自动备份」。"
        raise RestoreError(f"注册表导入失败：{detail}\n{rollback_msg}".strip())

    return auto


def _history_file(cat: dict) -> Path:
    return get_category_dir(cat) / "history.json"


def load_history(cat: dict) -> list:
    hf = _history_file(cat)
    if not hf.exists():
        return []
    try:
        data = json.loads(hf.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict)]
    except Exception:
        pass
    return []


def append_history(cat: dict, record: dict) -> None:
    d = get_category_dir(cat)
    d.mkdir(parents=True, exist_ok=True)
    data = load_history(cat)
    data.insert(0, record)
    hf = _history_file(cat)
    hf.write_text(json.dumps(data[:200], ensure_ascii=False, indent=2), encoding="utf-8")


def restart_explorer():
    """重启资源管理器（结束 explorer.exe，若系统没有自动拉起则手动启动）。返回 (ok, message)。"""
    run_cmd(["taskkill", "/f", "/im", "explorer.exe"], timeout=30)
    time.sleep(1.4)
    _code, out, _err = run_cmd(["tasklist", "/fi", "imagename eq explorer.exe", "/nh"], timeout=30)
    if "explorer.exe" not in out.lower():
        try:
            subprocess.Popen(
                ["explorer.exe"],
                creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except Exception as exc:
            return False, f"启动资源管理器失败：{exc}"
        time.sleep(1.0)
    return True, "资源管理器已重启"


# ============================================================ 标签逻辑


def load_custom_tags() -> dict:
    if not TAGS_FILE.exists():
        return {}
    try:
        data = json.loads(TAGS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_custom_tags(data: dict) -> None:
    BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
    TAGS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def get_custom_tags(cat_id: str) -> list:
    return [t for t in load_custom_tags().get(cat_id, []) if isinstance(t, str)]


def get_all_tags(cat: dict) -> list:
    seen = set()
    out = []
    for t in list(cat.get("default_tags", [])) + get_custom_tags(cat["id"]):
        t = str(t).strip()
        k = t.lower()
        if k and k not in seen:
            seen.add(k)
            out.append(t)
    return out


def add_custom_tag(cat_id: str, tag: str) -> bool:
    data = load_custom_tags()
    cur = [t for t in data.get(cat_id, []) if isinstance(t, str)]
    if any(t.lower() == tag.lower() for t in cur):
        return False
    cur.append(tag)
    data[cat_id] = cur
    save_custom_tags(data)
    return True


def remove_custom_tag(cat_id: str, tag: str) -> None:
    data = load_custom_tags()
    cur = [t for t in data.get(cat_id, []) if isinstance(t, str)]
    data[cat_id] = [t for t in cur if t != tag]
    save_custom_tags(data)


def category_matches(cat: dict, query: str) -> bool:
    q = query.strip().lower()
    if not q:
        return True
    haystacks = [cat["name"], cat["summary"], cat["description"]] + get_all_tags(cat)
    return any(q in h.lower() for h in haystacks)


# ============================================================ 配色常量

COLORS = {
    "bg": "#F4F6FB",
    "card": "#FFFFFF",
    "text": "#1F2937",
    "sub": "#6B7280",
    "muted": "#9AA3B2",
    "line": "#E5E7EB",
    "primary": "#3B6FF6",
    "primary_dark": "#2F5AD6",
    "primary_bg": "#EAF1FF",
    "danger": "#DC2626",
    "danger_bg": "#FDECEC",
    "success": "#16A34A",
    "success_bg": "#E7F7EC",
    "status_bg": "#EDF1F8",
}


def pick_font_family() -> str:
    try:
        families = set(tkfont.families())
    except Exception:
        families = set()
    for cand in (
        "Microsoft YaHei UI",
        "Microsoft YaHei",
        "PingFang SC",
        "Noto Sans CJK SC",
        "WenQuanYi Micro Hei",
        "Segoe UI",
        "Arial",
    ):
        if cand in families:
            return cand
    return "TkDefaultFont"


# ============================================================ 自定义控件


class ScrollFrame(tk.Frame):
    """带垂直滚动条的容器，滚动内容放在 .inner 里。"""

    def __init__(self, master, bg):
        super().__init__(master, bg=bg)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0, yscrollincrement=24)
        self.vsb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.vsb.set)
        self.vsb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", self._on_inner_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)

    def _on_inner_configure(self, _event=None):
        try:
            self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        except tk.TclError:
            pass

    def _on_canvas_configure(self, event):
        self.canvas.itemconfigure(self._win, width=event.width)


class FlowFrame(tk.Frame):
    """自动换行的流式容器，用于标签 chips。"""

    def __init__(self, master, bg, gap=6):
        super().__init__(master, bg=bg, height=26)
        self._gap = gap
        self._cur_height = 26
        self._pending = None
        self.pack_propagate(False)
        self.bind("<Configure>", self._schedule)

    def _schedule(self, _event=None):
        if self._pending is None:
            try:
                self._pending = self.after(10, self.reflow)
            except tk.TclError:
                self._pending = None

    def add(self, widget):
        widget.place(x=0, y=0)
        self._schedule()

    def reflow(self):
        self._pending = None
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        width = self.winfo_width()
        if width <= 1:
            width = 700
        x = y = row_h = 0
        for child in self.winfo_children():
            w = child.winfo_reqwidth()
            h = child.winfo_reqheight()
            if x > 0 and x + w > width:
                x = 0
                y += row_h + self._gap
                row_h = 0
            child.place(x=x, y=y)
            x += w + self._gap
            row_h = max(row_h, h)
        total = max(y + row_h, 26)
        if total != self._cur_height:
            self._cur_height = total
            try:
                self.configure(height=total)
            except tk.TclError:
                pass


# ============================================================ 主界面


class App:
    def __init__(self, root: tk.Tk, initial_open: str = None):
        self.root = root
        self.root.title(APP_TITLE)
        self.root.configure(bg=COLORS["bg"])
        self.root.minsize(920, 620)
        self.family = pick_font_family()
        self.root.option_add("*Font", (self.family, 10))
        self._setup_ttk()
        self._center_window(1180, 780)

        self.busy = False
        self.current_category = None
        self.active_tab = "restore"
        self.view = None
        self._grid_cols = None
        self._placeholder_active = True
        self._search_trace_id = None

        # 底部状态栏（先 pack 底部，再放内容容器）
        self.status_var = tk.StringVar(value="就绪")
        status_bar = tk.Frame(self.root, bg=COLORS["status_bg"], height=30)
        status_bar.pack(side="bottom", fill="x")
        status_bar.pack_propagate(False)
        tk.Label(
            status_bar, textvariable=self.status_var, font=self.F(9),
            bg=COLORS["status_bg"], fg=COLORS["sub"], anchor="w",
        ).pack(side="left", padx=14)
        tk.Label(
            status_bar, text=f"备份目录：{BACKUP_ROOT.name}\\", font=self.F(9),
            bg=COLORS["status_bg"], fg=COLORS["muted"], anchor="e",
        ).pack(side="right", padx=14)

        self.container = tk.Frame(self.root, bg=COLORS["bg"])
        self.container.pack(fill="both", expand=True)

        # 搜索框变量（全局只建一次，主页复用）
        self.search_var = tk.StringVar()
        self.search_var.set(PLACEHOLDER_TEXT)
        self.search_var.trace_add("write", self._on_search_changed)

        # 鼠标滚轮：全局分发到指针所在的 ScrollFrame
        self.root.bind_all("<MouseWheel>", self._on_mousewheel)
        # Ctrl+F 聚焦搜索
        self.root.bind_all("<Control-f>", self._shortcut_search)
        self.root.bind_all("<Control-F>", self._shortcut_search)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        if initial_open and initial_open in CATEGORY_MAP:
            self.show_detail(CATEGORY_MAP[initial_open])
        else:
            self.show_home()

    # ------------------------------------------------------------ 基础工具

    def F(self, size=10, bold=False):
        return (self.family, size, "bold" if bold else "normal")

    def _setup_ttk(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(
            "Vertical.TScrollbar",
            gripcount=0,
            background="#D5DBE6",
            darkcolor="#D5DBE6",
            lightcolor="#D5DBE6",
            troughcolor=COLORS["bg"],
            bordercolor=COLORS["bg"],
            arrowcolor="#8A94A6",
            arrowsize=13,
            width=10,
        )
        style.map("Vertical.TScrollbar", background=[("active", "#BAC4D6")])

    def _center_window(self, w: int, h: int):
        self.root.update_idletasks()
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        w = min(w, max(920, sw - 80))
        h = min(h, max(620, sh - 120))
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2 - 20)
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def make_button(self, parent, text, command, kind="primary", size=10, bold=False, padx=14, pady=6, bg=None):
        """扁平自绘按钮（Label + 悬停变色），避免 Windows 原生按钮的过时样式。"""
        parent_bg = bg or parent.cget("bg")
        border = None
        if kind == "primary":
            normal_bg, normal_fg = COLORS["primary"], "#FFFFFF"
            hover_bg, hover_fg = COLORS["primary_dark"], "#FFFFFF"
        elif kind == "soft":
            normal_bg, normal_fg = COLORS["primary_bg"], COLORS["primary"]
            hover_bg, hover_fg = "#D9E6FF", COLORS["primary_dark"]
        elif kind == "danger":
            normal_bg, normal_fg = COLORS["danger_bg"], COLORS["danger"]
            hover_bg, hover_fg = "#F9D5D6", "#C93A3F"
        elif kind == "link":
            normal_bg, normal_fg = parent_bg, COLORS["primary"]
            hover_bg, hover_fg = parent_bg, COLORS["primary_dark"]
        else:  # outline
            normal_bg, normal_fg = "#FFFFFF", COLORS["text"]
            hover_bg, hover_fg = "#F3F7FF", COLORS["primary"]
            border = "#D8DEE8"
        btn = tk.Label(
            parent, text=text, font=self.F(size, bold), bg=normal_bg, fg=normal_fg,
            padx=padx, pady=pady, cursor="hand2",
        )
        if border:
            btn.configure(highlightthickness=1, highlightbackground=border, highlightcolor=border)

        def on_enter(_e=None):
            try:
                btn.configure(bg=hover_bg, fg=hover_fg)
                if border:
                    btn.configure(highlightbackground=COLORS["primary"])
            except tk.TclError:
                pass

        def on_leave(_e=None):
            try:
                btn.configure(bg=normal_bg, fg=normal_fg)
                if border:
                    btn.configure(highlightbackground=border)
            except tk.TclError:
                pass

        def on_click(_e=None):
            try:
                if btn.winfo_exists():
                    command()
            except tk.TclError:
                pass

        btn.bind("<Enter>", on_enter)
        btn.bind("<Leave>", on_leave)
        btn.bind("<Button-1>", on_click)
        return btn

    def make_chip(self, parent, text, bg="#F1F3F8", fg="#4B5563", command=None, bold=False, border=None):
        chip = tk.Label(
            parent, text=text, font=self.F(9, bold), bg=bg, fg=fg,
            padx=9, pady=4, cursor="hand2" if command else "",
        )
        if border:
            chip.configure(highlightthickness=1, highlightbackground=border, highlightcolor=border)
        if command is not None:
            chip.bind("<Button-1>", lambda e: command())
        return chip

    def _clear_view(self):
        if self.view is not None:
            try:
                self.view.destroy()
            except tk.TclError:
                pass
            self.view = None

    def _set_busy(self, busy: bool, message: str = None):
        self.busy = busy
        try:
            if message is not None:
                self.status_var.set(message)
            elif not busy:
                self.status_var.set("就绪")
            self.root.configure(cursor="watch" if busy else "")
        except tk.TclError:
            pass

    def _run_background(self, work, on_done):
        def runner():
            try:
                result = work()
            except Exception as exc:
                result = exc
            try:
                self.root.after(0, lambda: on_done(result))
            except tk.TclError:
                pass
        threading.Thread(target=runner, daemon=True).start()

    # ------------------------------------------------------------ 全局事件

    def _on_mousewheel(self, event):
        try:
            w = self.root.winfo_containing(event.x_root, event.y_root)
        except Exception:
            w = None
        while w is not None:
            if isinstance(w, tk.Canvas):
                delta = event.delta
                steps = int(delta / 120) if abs(delta) >= 120 else (1 if delta > 0 else -1)
                try:
                    w.yview_scroll(-steps * 3, "units")
                except tk.TclError:
                    pass
                return "break"
            if isinstance(w, ScrollFrame):
                delta = event.delta
                steps = int(delta / 120) if abs(delta) >= 120 else (1 if delta > 0 else -1)
                try:
                    w.canvas.yview_scroll(-steps * 3, "units")
                except tk.TclError:
                    pass
                return "break"
            w = getattr(w, "master", None)
        return None

    def _shortcut_search(self, _event=None):
        if self.current_category is not None:
            self.show_home()
            self.root.after(60, self._focus_search)
        else:
            self._focus_search()
        return "break"

    def _focus_search(self):
        if hasattr(self, "search_entry"):
            try:
                if self.search_entry.winfo_exists():
                    self.search_entry.focus_set()
                    self._enter_search()
            except tk.TclError:
                pass

    def _open_repo_link(self):
        if REPO_URL and REPO_URL != "XXX":
            try:
                webbrowser.open(REPO_URL)
            except Exception:
                pass

    def on_close(self):
        if self.busy:
            messagebox.showinfo("请稍候", "正在执行注册表操作，请等操作完成后再关闭窗口。", parent=self.root)
            return
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    # ------------------------------------------------------------ 主页

    def show_home(self):
        if self.busy:
            return
        self.current_category = None
        self._clear_view()
        bg = COLORS["bg"]
        frame = tk.Frame(self.container, bg=bg)
        frame.pack(fill="both", expand=True)
        self.view = frame

        scroll = ScrollFrame(frame, bg)
        scroll.pack(fill="both", expand=True)
        content = tk.Frame(scroll.inner, bg=bg)
        content.pack(fill="both", expand=True, padx=34, pady=(24, 24))
        self.home_content = content

        # 顶部栏：左上角搜索，右上角品牌
        top = tk.Frame(content, bg=bg)
        top.pack(fill="x")

        search_wrap = tk.Frame(
            top, bg=COLORS["card"], highlightthickness=1,
            highlightbackground=COLORS["line"], highlightcolor=COLORS["primary"],
        )
        search_wrap.pack(side="left")
        search_btn = tk.Label(
            search_wrap, text="🔍", font=self.F(11), bg=COLORS["card"],
            fg=COLORS["sub"], padx=12, pady=9, cursor="hand2",
        )
        search_btn.pack(side="left")
        self.search_entry = tk.Entry(
            search_wrap, textvariable=self.search_var, font=self.F(11),
            bg=COLORS["card"], fg=COLORS["muted"], relief="flat", bd=0,
            width=28, insertbackground=COLORS["text"],
        )
        self.search_entry.pack(side="left", padx=(0, 14), pady=9)
        search_btn.bind("<Button-1>", lambda e: self._focus_search())
        search_wrap.bind("<Button-1>", lambda e: self._focus_search())
        self.search_entry.bind("<FocusIn>", self._enter_search)
        self.search_entry.bind("<FocusOut>", self._leave_search)
        self.search_entry.bind("<Return>", self._search_enter)
        self.search_entry.bind("<Escape>", self._search_escape)

        brand = tk.Frame(top, bg=bg)
        brand.pack(side="right", padx=(20, 0))
        prefix_lbl = tk.Label(
            brand, text=f"{APP_NAME} --Zeray制作 求求star! 链接:", font=self.F(10, "bold"),
            bg=bg, fg=COLORS["text"],
        )
        prefix_lbl.grid(row=0, column=0, sticky="e")
        link_lbl = tk.Label(
            brand, text=REPO_URL, font=self.F(10, "bold"), bg=bg, fg=COLORS["primary"],
            cursor="hand2",
        )
        link_lbl.grid(row=0, column=1, sticky="w")
        link_lbl.bind("<Button-1>", lambda e: self._open_repo_link())
        link_lbl.bind("<Enter>", lambda e: link_lbl.configure(fg=COLORS["primary_dark"]))
        link_lbl.bind("<Leave>", lambda e: link_lbl.configure(fg=COLORS["primary"]))
        sub_lbl = tk.Label(
            brand, text=f"共 {len(CATEGORIES)} 个备份分类 · v{APP_VERSION}", font=self.F(9),
            bg=bg, fg=COLORS["sub"],
        )
        sub_lbl.grid(row=1, column=0, columnspan=2, sticky="e", pady=(2, 0))
        brand_state = {"narrow": None}

        def on_top_resize(event):
            narrow = event.width < 1010
            if brand_state["narrow"] == narrow:
                return
            brand_state["narrow"] = narrow
            try:
                if narrow:
                    link_lbl.grid_configure(row=1, column=0, sticky="e")
                    sub_lbl.grid_configure(row=2, column=0, columnspan=1)
                else:
                    link_lbl.grid_configure(row=0, column=1, sticky="w")
                    sub_lbl.grid_configure(row=1, column=0, columnspan=2)
            except tk.TclError:
                pass

        top.bind("<Configure>", on_top_resize)

        head = tk.Frame(content, bg=bg)
        head.pack(fill="x", pady=(26, 10))
        tk.Label(head, text="选择要备份 / 恢复的功能", font=self.F(15, "bold"), bg=bg, fg=COLORS["text"]).pack(side="left")
        self.count_label = tk.Label(head, text="", font=self.F(9), bg=bg, fg=COLORS["sub"])
        self.count_label.pack(side="right", pady=(8, 0))

        self.grid_frame = tk.Frame(content, bg=bg)
        self.grid_frame.pack(fill="x")
        self.grid_frame.bind("<Configure>", self._on_grid_resize)

        self._grid_cols = self._calc_cols(max(self.root.winfo_width() - 80, 700))
        self.render_cards()

    def _calc_cols(self, width: int) -> int:
        return max(1, min(3, int(width // 320)))

    def _on_grid_resize(self, event):
        cols = self._calc_cols(event.width)
        if cols != self._grid_cols:
            self._grid_cols = cols
            self.render_cards()

    # 搜索框占位文字与事件

    def _enter_search(self, _e=None):
        if self._placeholder_active:
            self._placeholder_active = False
            self.search_var.set("")
            try:
                self.search_entry.configure(fg=COLORS["text"])
            except tk.TclError:
                pass

    def _leave_search(self, _e=None):
        try:
            if not self.search_var.get().strip():
                self._placeholder_active = True
                self.search_var.set(PLACEHOLDER_TEXT)
                self.search_entry.configure(fg=COLORS["muted"])
        except tk.TclError:
            pass

    def current_query(self) -> str:
        if self._placeholder_active:
            return ""
        try:
            return self.search_var.get().strip()
        except Exception:
            return ""

    def _on_search_changed(self, *_args):
        if self._placeholder_active:
            return
        if self.current_category is None and self.view is not None:
            self.render_cards()

    def _search_enter(self, _e=None):
        q = self.current_query()
        if not q:
            return
        matched = [c for c in CATEGORIES if category_matches(c, q)]
        if len(matched) == 1:
            self.show_detail(matched[0])

    def _search_escape(self, _e=None):
        self._placeholder_active = False
        self.search_var.set("")
        try:
            self.search_entry.configure(fg=COLORS["text"])
        except tk.TclError:
            pass
        self.render_cards()

    def render_cards(self):
        try:
            if self.view is None or not self.grid_frame.winfo_exists():
                return
        except tk.TclError:
            return
        for w in self.grid_frame.winfo_children():
            w.destroy()

        q = self.current_query()
        matched = [c for c in CATEGORIES if category_matches(c, q)]
        if q:
            self.count_label.configure(text=f"找到 {len(matched)} 个分类")
        else:
            self.count_label.configure(text=f"共 {len(matched)} 个分类")

        cols = self._grid_cols or 3
        if not matched:
            empty = tk.Frame(
                self.grid_frame, bg=COLORS["card"], highlightthickness=1,
                highlightbackground=COLORS["line"],
            )
            empty.grid(row=0, column=0, columnspan=cols, sticky="ew", pady=8)
            tk.Label(empty, text="🔍", font=self.F(22), bg=COLORS["card"], fg=COLORS["muted"]).pack(pady=(30, 4))
            tk.Label(empty, text="没有找到相关功能", font=self.F(12, "bold"), bg=COLORS["card"], fg=COLORS["text"]).pack()
            tk.Label(
                empty, text="试试其它关键词，或搜索标签（例如「桌面」「网络」「右键」）",
                font=self.F(9), bg=COLORS["card"], fg=COLORS["sub"],
            ).pack(pady=(4, 30))
            return

        for c in range(cols):
            self.grid_frame.grid_columnconfigure(c, weight=1, uniform="cards")
        for idx, cat in enumerate(matched):
            r, c = divmod(idx, cols)
            card = self._build_card(self.grid_frame, cat)
            card.grid(row=r, column=c, sticky="nsew", padx=6, pady=6)

    def _build_card(self, parent, cat: dict):
        bg = COLORS["card"]
        card = tk.Frame(
            parent, bg=bg, highlightthickness=1, highlightbackground=COLORS["line"],
            highlightcolor=COLORS["line"], cursor="hand2",
        )
        body = tk.Frame(card, bg=bg)
        body.pack(fill="both", expand=True, padx=16, pady=14)

        top = tk.Frame(body, bg=bg)
        top.pack(fill="x")
        icon_wrap = tk.Frame(top, bg=cat["soft"], width=42, height=42)
        icon_wrap.pack(side="left", anchor="n")
        icon_wrap.pack_propagate(False)
        tk.Label(icon_wrap, text=cat["icon"], font=self.F(16), bg=cat["soft"], fg=cat["accent"]).place(
            relx=0.5, rely=0.5, anchor="center",
        )

        text_col = tk.Frame(top, bg=bg)
        text_col.pack(side="left", fill="x", expand=True, padx=(12, 0))
        tk.Label(
            text_col, text=cat["name"], font=self.F(12, "bold"), bg=bg,
            fg=COLORS["text"], anchor="w", justify="left",
        ).pack(fill="x")
        summary_lbl = tk.Label(
            text_col, text=cat["summary"], font=self.F(9), bg=bg,
            fg=COLORS["sub"], anchor="w", justify="left", wraplength=240,
        )
        summary_lbl.pack(fill="x", pady=(4, 0))

        tags = get_all_tags(cat)
        tag_text = "  ".join(f"#{t}" for t in tags[:4]) + ("  …" if len(tags) > 4 else "")
        tk.Label(
            body, text=tag_text, font=self.F(9), bg=bg, fg=cat["accent"],
            anchor="w", justify="left",
        ).pack(fill="x", pady=(10, 0))

        bottom = tk.Frame(body, bg=bg)
        bottom.pack(fill="x", pady=(10, 0))
        bk_n = len(list_backups(cat))
        rs_n = len(load_history(cat))
        tk.Label(bottom, text=f"备份 {bk_n} · 恢复 {rs_n}", font=self.F(9), bg=bg, fg=COLORS["sub"]).pack(side="left")
        tk.Label(bottom, text="进入 →", font=self.F(9, "bold"), bg=bg, fg=COLORS["primary"]).pack(side="right")

        def on_resize(event, lbl=summary_lbl):
            try:
                lbl.configure(wraplength=max(140, event.width - 106))
            except tk.TclError:
                pass

        card.bind("<Configure>", on_resize)

        def enter(_e=None):
            try:
                card.configure(highlightbackground=COLORS["primary"])
            except tk.TclError:
                pass

        def leave(_e=None):
            try:
                card.configure(highlightbackground=COLORS["line"])
            except tk.TclError:
                pass

        def click(_e=None):
            if self.busy:
                return
            self.show_detail(cat)

        def bind_children(w):
            w.bind("<Enter>", enter, add="+")
            w.bind("<Leave>", leave, add="+")
            w.bind("<Button-1>", click, add="+")
            for ch in w.winfo_children():
                bind_children(ch)

        bind_children(card)
        return card

    # ------------------------------------------------------------ 详情页

    def show_detail(self, cat: dict, tab: str = None):
        if self.busy:
            return
        if tab is None:
            tab = "restore"
        self.current_category = cat
        self.active_tab = tab
        self._clear_view()
        bg = COLORS["bg"]
        frame = tk.Frame(self.container, bg=bg)
        frame.pack(fill="both", expand=True)
        self.view = frame

        scroll = ScrollFrame(frame, bg)
        scroll.pack(fill="both", expand=True)
        content = tk.Frame(scroll.inner, bg=bg)
        content.pack(fill="both", expand=True, padx=34, pady=(18, 30))

        # 顶栏：返回 + 备份目录提示
        top = tk.Frame(content, bg=bg)
        top.pack(fill="x")
        self.make_button(top, "←  返回分类", self.show_home, kind="link", size=10, padx=6, pady=2, bg=bg).pack(side="left")
        tk.Label(
            top, text=f"备份目录：backups\\{_safe_dirname(cat['name'])}", font=self.F(9),
            bg=bg, fg=COLORS["muted"],
        ).pack(side="right", pady=(4, 0))

        # 标题行
        title_row = tk.Frame(content, bg=bg)
        title_row.pack(fill="x", pady=(12, 0))
        icon_wrap = tk.Frame(title_row, bg=cat["soft"], width=44, height=44)
        icon_wrap.pack(side="left")
        icon_wrap.pack_propagate(False)
        tk.Label(icon_wrap, text=cat["icon"], font=self.F(18), bg=cat["soft"], fg=cat["accent"]).place(
            relx=0.5, rely=0.5, anchor="center",
        )
        tk.Label(
            title_row, text=cat["name"], font=self.F(18, "bold"), bg=bg, fg=COLORS["text"],
        ).pack(side="left", padx=(12, 0))

        # 标签区：默认标签 + 自定义标签（带 ×）+ 添加按钮
        tags_row = tk.Frame(content, bg=bg)
        tags_row.pack(fill="x", pady=(12, 0))
        tk.Label(tags_row, text="标签", font=self.F(9), bg=bg, fg=COLORS["sub"]).pack(side="left", anchor="n", pady=5)
        flow = FlowFrame(tags_row, bg=bg)
        flow.pack(side="left", fill="x", expand=True, padx=(8, 0))
        for t in cat.get("default_tags", []):
            flow.add(self.make_chip(flow, f"#{t}"))
        for t in get_custom_tags(cat["id"]):
            flow.add(
                self.make_chip(
                    flow, f"#{t}  ×", bg=COLORS["primary_bg"], fg=COLORS["primary"], bold=True,
                    command=(lambda tt=t: self.on_remove_tag(tt)),
                )
            )
        add_chip = self.make_chip(
            flow, "＋ 添加标签", bg="#FFFFFF", fg=COLORS["primary"], bold=True,
            command=self.on_add_tag, border="#C9D6F5",
        )
        flow.add(add_chip)
        flow.after(30, flow.reflow)

        # 介绍卡片：有什么用
        intro = tk.Frame(content, bg=COLORS["card"], highlightthickness=1, highlightbackground=COLORS["line"])
        intro.pack(fill="x", pady=(14, 0))
        intro_in = tk.Frame(intro, bg=COLORS["card"])
        intro_in.pack(fill="x", padx=18, pady=14)
        intro_head = tk.Frame(intro_in, bg=COLORS["card"])
        intro_head.pack(fill="x")
        tk.Label(
            intro_head, text="有什么用", font=self.F(9, "bold"), bg=cat["soft"], fg=cat["accent"], padx=8, pady=2,
        ).pack(side="left")
        if cat.get("restart_explorer"):
            self.make_button(
                intro_head, "重启资源管理器", self.on_restart_explorer, kind="outline",
                size=9, padx=10, pady=3,
            ).pack(side="right")
        desc = tk.Label(
            intro_in, text=cat["description"], font=self.F(10), bg=COLORS["card"],
            fg="#374151", justify="left", anchor="w", wraplength=900,
        )
        desc.pack(fill="x", pady=(10, 0))
        intro_in.bind("<Configure>", lambda e, w=desc: self._set_wrap(w, e.width - 4))

        # 两个小分页：恢复 / 备份
        tabs_row = tk.Frame(content, bg=bg)
        tabs_row.pack(fill="x", pady=(18, 12))
        for label, key in (("恢复", "restore"), ("备份", "backup")):
            active = (self.active_tab == key)
            btn = self.make_button(
                tabs_row, label, (lambda k=key: self.switch_tab(k)),
                kind="primary" if active else "outline", size=10, bold=True, padx=22, pady=6,
            )
            btn.pack(side="left", padx=(0, 8))

        panel = tk.Frame(content, bg=bg)
        panel.pack(fill="x")
        if self.active_tab == "restore":
            self._build_restore_tab(panel, cat)
        else:
            self._build_backup_tab(panel, cat)

    def _set_wrap(self, widget, width):
        try:
            widget.configure(wraplength=max(200, int(width)))
        except tk.TclError:
            pass

    def switch_tab(self, key: str):
        if self.busy or self.current_category is None or key == self.active_tab:
            return
        self.show_detail(self.current_category, tab=key)

    def _card_row(self, parent):
        row = tk.Frame(parent, bg=COLORS["card"], highlightthickness=1, highlightbackground=COLORS["line"])
        row.pack(fill="x", pady=(0, 8))
        inner = tk.Frame(row, bg=COLORS["card"])
        inner.pack(fill="x", padx=16, pady=12)
        return inner

    def _build_empty_state(self, parent, icon, title, hint):
        box = tk.Frame(parent, bg=COLORS["card"], highlightthickness=1, highlightbackground=COLORS["line"])
        box.pack(fill="x")
        inner = tk.Frame(box, bg=COLORS["card"])
        inner.pack(pady=34)
        tk.Label(inner, text=icon, font=self.F(26), bg=COLORS["card"], fg="#C3CBD9").pack()
        tk.Label(inner, text=title, font=self.F(12, "bold"), bg=COLORS["card"], fg=COLORS["text"]).pack(pady=(8, 4))
        tk.Label(
            inner, text=hint, font=self.F(9), bg=COLORS["card"], fg=COLORS["sub"], justify="center",
        ).pack()

    # 恢复分页

    def _build_restore_tab(self, parent, cat: dict):
        bg = COLORS["bg"]
        head = tk.Frame(parent, bg=bg)
        head.pack(fill="x")
        left = tk.Frame(head, bg=bg)
        left.pack(side="left")
        tk.Label(left, text="恢复记录", font=self.F(12, "bold"), bg=bg, fg=COLORS["text"]).pack(side="left")
        history = load_history(cat)
        tk.Label(left, text=f"共 {len(history)} 条", font=self.F(9), bg=bg, fg=COLORS["sub"]).pack(
            side="left", padx=(8, 0), pady=(4, 0),
        )
        self.make_button(
            head, "从备份恢复…", self.on_open_restore_picker, kind="primary", size=9, padx=12, pady=5,
        ).pack(side="right")
        tk.Label(
            parent, text="每次执行恢复后，这里都会留下一条恢复记录，方便回看恢复是否成功。",
            font=self.F(9), bg=bg, fg=COLORS["sub"], anchor="w",
        ).pack(fill="x", pady=(8, 10))

        if not history:
            self._build_empty_state(
                parent, "🗂", "暂无恢复记录",
                "在「备份」分页创建备份后，可随时恢复到备份时的状态；\n每次恢复的结果都会记录在这里。",
            )
            return
        for rec in history:
            self._build_history_row(parent, rec)

    def _build_history_row(self, parent, rec: dict):
        inner = self._card_row(parent)
        card_bg = COLORS["card"]
        top = tk.Frame(inner, bg=card_bg)
        top.pack(fill="x")
        ok = rec.get("result") == "成功"
        badge = tk.Label(
            top, text="成功" if ok else "失败", font=self.F(9, "bold"),
            bg=COLORS["success_bg"] if ok else COLORS["danger_bg"],
            fg=COLORS["success"] if ok else COLORS["danger"], padx=8, pady=2,
        )
        badge.pack(side="left")
        tk.Label(
            top, text=f"恢复时间  {rec.get('time', '')}", font=self.F(10, "bold"),
            bg=card_bg, fg=COLORS["text"],
        ).pack(side="left", padx=(10, 0))
        if rec.get("auto_backup"):
            tk.Label(
                top, text="已自动创建恢复前备份", font=self.F(9), bg=card_bg, fg=COLORS["sub"],
            ).pack(side="right")

        src_name = rec.get("backup_name") or ""
        src_time = rec.get("backup_created_at") or ""
        src_file = rec.get("backup") or ""
        if src_name:
            src_line = (
                f"来源备份：{src_name}（{src_time} · {src_file}）"
                if src_file
                else f"来源备份：{src_name}（{src_time}）"
            )
        else:
            src_line = f"来源备份：{src_time}" + (f"（{src_file}）" if src_file else "")
        tk.Label(
            inner, text=src_line, font=self.F(9), bg=card_bg, fg=COLORS["sub"], anchor="w",
        ).pack(fill="x", pady=(6, 0))

        msg = rec.get("message") or ""
        if msg:
            msg_lbl = tk.Label(
                inner, text=msg, font=self.F(9), bg=card_bg,
                fg=COLORS["sub"] if ok else COLORS["danger"],
                anchor="w", justify="left", wraplength=860,
            )
            msg_lbl.pack(fill="x", pady=(4, 0))
            inner.bind("<Configure>", lambda e, w=msg_lbl: self._set_wrap(w, e.width - 4))

    # 备份分页

    def _build_backup_tab(self, parent, cat: dict):
        bg = COLORS["bg"]
        head = tk.Frame(parent, bg=bg)
        head.pack(fill="x")
        left = tk.Frame(head, bg=bg)
        left.pack(side="left")
        tk.Label(left, text="备份记录", font=self.F(12, "bold"), bg=bg, fg=COLORS["text"]).pack(side="left")
        backups = list_backups(cat)
        tk.Label(left, text=f"共 {len(backups)} 条", font=self.F(9), bg=bg, fg=COLORS["sub"]).pack(
            side="left", padx=(8, 0), pady=(4, 0),
        )
        self.make_button(
            head, "＋ 立即备份", self.on_create_backup, kind="primary", size=9, padx=12, pady=5,
        ).pack(side="right")
        if cat.get("tunable"):
            self.make_button(
                head, "微调备份", self.on_open_fine_tune, kind="outline", size=9, padx=12, pady=5,
            ).pack(side="right", padx=(0, 8))
        hint_lines = [
            f"备份文件保存在程序根目录的 backups\\{_safe_dirname(cat['name'])} 文件夹中，也可以手动去该目录查看。"
        ]
        if cat.get("tunable"):
            items = list_tunable_items(cat)
            live_n = sum(1 for it in items if it.get("exists", True))
            saved = get_saved_fine_tune(cat["id"])
            if saved is None:
                hint_lines.append(f"当前未保存微调设置，备份时会备份全部 {live_n} 项；点击「微调备份」可按需勾选要备份的内容。")
            else:
                hint_lines.append(f"已保存微调设置：只备份勾选的 {len(saved)} 项（当前系统共 {live_n} 项）；点击「微调备份」可修改。")
        tk.Label(
            parent, text="\n".join(hint_lines), font=self.F(9), bg=bg, fg=COLORS["sub"],
            anchor="w", justify="left",
        ).pack(fill="x", pady=(8, 10))

        if not backups:
            self._build_empty_state(
                parent, "📭", "暂无备份记录",
                "点击右上角「立即备份」，把当前状态保存一份；\n之后可以随时点击「恢复」回到备份时的状态。",
            )
            return
        for rec in backups:
            self._build_backup_row(parent, cat, rec)

    def _build_backup_row(self, parent, cat: dict, rec: dict):
        inner = self._card_row(parent)
        card_bg = COLORS["card"]
        top = tk.Frame(inner, bg=card_bg)
        top.pack(fill="x")
        left = tk.Frame(top, bg=card_bg)
        left.pack(side="left", fill="x", expand=True)

        title_row = tk.Frame(left, bg=card_bg)
        title_row.pack(anchor="w")
        if rec.get("name"):
            tk.Label(
                title_row, text=rec["name"], font=self.F(11, "bold"), bg=card_bg, fg=COLORS["text"],
            ).pack(side="left")
            tk.Label(
                title_row, text=rec["created_at"], font=self.F(9), bg=card_bg, fg=COLORS["sub"],
            ).pack(side="left", padx=(8, 0), pady=(1, 0))
        else:
            tk.Label(
                title_row, text=rec["created_at"], font=self.F(11, "bold"), bg=card_bg, fg=COLORS["text"],
            ).pack(side="left")
        if rec.get("note"):
            tk.Label(
                title_row, text=rec["note"], font=self.F(8), bg=COLORS["primary_bg"],
                fg=COLORS["primary"], padx=6, pady=1,
            ).pack(side="left", padx=(8, 0))
        info = f"大小 {_human_size(rec['size'])} · 注册表项 {len(rec.get('included_keys') or [])} 个 · 文件 {rec['filename']}"
        tk.Label(left, text=info, font=self.F(9), bg=card_bg, fg=COLORS["sub"]).pack(anchor="w", pady=(4, 0))

        btns = tk.Frame(top, bg=card_bg)
        btns.pack(side="right", anchor="n")
        self.make_button(
            btns, "恢复", (lambda r=rec: self.on_restore_click(r)),
            kind="soft", size=9, padx=12, pady=4, bold=True,
        ).pack(side="left")
        self.make_button(
            btns, "删除", (lambda r=rec: self.on_delete_click(r)),
            kind="danger", size=9, padx=12, pady=4,
        ).pack(side="left", padx=(8, 0))

    # ------------------------------------------------------------ 动作处理

    def ask_backup_name(self, cat: dict):
        """弹窗给本次备份起名。返回名称字符串（可为空字符串）；取消返回 None。"""
        bg = COLORS["bg"]
        dlg = tk.Toplevel(self.root)
        dlg.title("新建备份")
        dlg.configure(bg=bg)
        dlg.transient(self.root)
        dlg.resizable(False, False)
        wrap = tk.Frame(dlg, bg=bg)
        wrap.pack(fill="both", expand=True, padx=22, pady=18)
        tk.Label(
            wrap, text=f"给《{cat['name']}》的这次备份起个名字", font=self.F(12, "bold"),
            bg=bg, fg=COLORS["text"],
        ).pack(anchor="w")
        tk.Label(
            wrap, text="留空也可以，留空时只显示备份时间。", font=self.F(9), bg=bg, fg=COLORS["sub"],
        ).pack(anchor="w", pady=(4, 10))

        entry_wrap = tk.Frame(
            wrap, bg=COLORS["card"], highlightthickness=1,
            highlightbackground=COLORS["line"], highlightcolor=COLORS["primary"],
        )
        entry_wrap.pack(fill="x")
        name_var = tk.StringVar()
        entry = tk.Entry(
            entry_wrap, textvariable=name_var, font=self.F(11), bg=COLORS["card"],
            fg=COLORS["text"], relief="flat", bd=0, insertbackground=COLORS["text"],
        )
        entry.pack(fill="x", padx=10, pady=9)

        result = {"value": None}

        def confirm(_e=None):
            result["value"] = name_var.get().strip()
            dlg.destroy()

        def cancel(_e=None):
            result["value"] = None
            dlg.destroy()

        btns = tk.Frame(wrap, bg=bg)
        btns.pack(fill="x", pady=(14, 0))
        self.make_button(btns, "开始备份", confirm, kind="primary", size=10, bold=True, padx=18, pady=6).pack(side="right")
        self.make_button(btns, "取消", cancel, kind="outline", size=10, padx=16, pady=6).pack(side="right", padx=(0, 8))
        entry.bind("<Return>", confirm)
        dlg.bind("<Escape>", cancel)
        dlg.protocol("WM_DELETE_WINDOW", cancel)

        dlg.update_idletasks()
        w, h = 460, 190
        rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
        rw, rh = self.root.winfo_width(), self.root.winfo_height()
        dlg.geometry(f"{w}x{h}+{rx + max(0, (rw - w) // 2)}+{ry + max(0, (rh - h) // 2)}")
        dlg.grab_set()
        entry.focus_set()
        dlg.wait_window()
        return result["value"]

    def on_create_backup(self, keys=None):
        if self.busy or self.current_category is None:
            return
        cat = self.current_category
        name = self.ask_backup_name(cat)
        if name is None:
            return
        if len(name) > 40:
            messagebox.showwarning("名称太长", "备份名称最多 40 个字。", parent=self.root)
            return
        self._start_backup(cat, name=name, keys=keys)

    def _start_backup(self, cat: dict, name: str = "", keys=None):
        if self.busy:
            return
        self._set_busy(True, f"正在备份《{cat['name']}》…")

        def work():
            return create_backup(cat, name=name, keys=keys)

        def done(result):
            self._set_busy(False)
            if isinstance(result, Exception):
                messagebox.showerror("备份失败", f"备份《{cat['name']}》失败：\n{result}", parent=self.root)
                self.show_detail(cat, tab="backup")
                return
            self.show_detail(cat, tab="backup")
            extra = ""
            if result.get("skipped_keys"):
                extra = "\n\n以下注册表项在当前系统中不存在，已跳过：\n" + "\n".join(result["skipped_keys"])
            name_line = f"备份名称：{result['name']}\n" if result.get("name") else ""
            messagebox.showinfo(
                "备份成功",
                f"《{cat['name']}》备份成功！\n\n{name_line}"
                f"保存时间：{result['created_at']}\n"
                f"保存位置：backups\\{_safe_dirname(cat['name'])}\\{result['filename']}\n"
                f"包含 {len(result['included_keys'])} 个注册表项{extra}",
                parent=self.root,
            )

        self._run_background(work, done)

    def on_restore_click(self, rec: dict):
        if self.busy or self.current_category is None:
            return
        cat = self.current_category
        file = rec["file"]
        if not file.exists():
            messagebox.showwarning("备份不存在", f"找不到备份文件：\n{file}\n可能已被手动删除。", parent=self.root)
            self.show_detail(cat, tab=self.active_tab)
            return
        target = rec["created_at"] + (f"（{rec['name']}）" if rec.get("name") else "")
        admin_line = ""
        try:
            if restore_requires_admin([], file) and not is_elevated():
                admin_line = "· 此备份包含默认程序关联（UserChoice），恢复时会弹出管理员授权（UAC）提示，请点「是」。\n"
        except Exception:
            pass
        ok = messagebox.askyesno(
            "确认恢复",
            f"即将把《{cat['name']}》恢复到 {target} 的备份状态。\n\n"
            "· 恢复前会自动备份当前状态，万一恢复错了还能再退回来。\n"
            f"{admin_line}"
            f"· 备份文件：{rec['filename']}\n\n是否继续？",
            parent=self.root,
        )
        if not ok:
            return
        self._do_restore(cat, rec)

    def _do_restore(self, cat: dict, rec: dict):
        self._set_busy(True, f"正在恢复《{cat['name']}》…")
        target = rec["created_at"] + (f"（{rec['name']}）" if rec.get("name") else "")

        def work():
            now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            try:
                auto = restore_backup(cat, rec["file"])
                append_history(
                    cat,
                    {
                        "time": now,
                        "backup": rec["filename"],
                        "backup_created_at": rec["created_at"],
                        "backup_name": rec.get("name", ""),
                        "result": "成功",
                        "message": f"已恢复到 {target} 的备份状态",
                        "auto_backup": auto["filename"] if auto else "",
                    },
                )
                return {"auto": auto}
            except Exception as exc:
                try:
                    append_history(
                        cat,
                        {
                            "time": now,
                            "backup": rec["filename"],
                            "backup_created_at": rec["created_at"],
                            "backup_name": rec.get("name", ""),
                            "result": "失败",
                            "message": str(exc),
                            "auto_backup": "",
                        },
                    )
                except Exception:
                    pass
                raise

        def done(result):
            self._set_busy(False)
            self.show_detail(cat, tab="restore")
            if isinstance(result, Exception):
                messagebox.showerror("恢复失败", f"恢复《{cat['name']}》失败：\n{result}", parent=self.root)
                return
            msg = f"《{cat['name']}》已恢复到 {target} 的备份状态。"
            if result.get("auto"):
                msg += f"\n\n恢复前已自动备份当前状态：\n{result['auto']['filename']}"
            if cat.get("restart_explorer"):
                again = messagebox.askyesno(
                    "恢复成功",
                    msg + "\n\n是否立即重启资源管理器让改动生效？\n（任务栏会短暂消失再出现，属于正常现象）",
                    parent=self.root,
                )
                if again:
                    self.on_restart_explorer(silent_success=True)
            else:
                messagebox.showinfo("恢复成功", msg, parent=self.root)

        self._run_background(work, done)

    def on_delete_click(self, rec: dict):
        if self.busy or self.current_category is None:
            return
        cat = self.current_category
        ok = messagebox.askyesno(
            "删除备份",
            f"确定要删除这条备份吗？\n\n{rec['filename']}\n（删除后无法找回）",
            parent=self.root,
        )
        if not ok:
            return
        try:
            delete_backup(rec["file"])
        except Exception as exc:
            messagebox.showerror("删除失败", f"删除备份失败：\n{exc}", parent=self.root)
            return
        self.show_detail(cat, tab="backup")

    def on_open_restore_picker(self):
        if self.busy or self.current_category is None:
            return
        cat = self.current_category
        backups = list_backups(cat)
        if not backups:
            messagebox.showinfo(
                "暂无备份",
                "当前分类还没有备份记录。\n请先切换到「备份」分页，点击「立即备份」创建一个。",
                parent=self.root,
            )
            return

        bg = COLORS["bg"]
        dlg = tk.Toplevel(self.root)
        dlg.title("从备份恢复")
        dlg.configure(bg=bg)
        dlg.transient(self.root)
        dlg.resizable(False, False)
        wrap = tk.Frame(dlg, bg=bg)
        wrap.pack(fill="both", expand=True, padx=20, pady=16)
        tk.Label(
            wrap, text=f"选择要将《{cat['name']}》恢复到的备份", font=self.F(12, "bold"),
            bg=bg, fg=COLORS["text"],
        ).pack(anchor="w")
        tk.Label(
            wrap, text="恢复前会自动备份当前状态，不用担心恢复错。", font=self.F(9), bg=bg, fg=COLORS["sub"],
        ).pack(anchor="w", pady=(4, 10))

        scroll = ScrollFrame(wrap, bg)
        scroll.pack(fill="both", expand=True)
        scroll.canvas.configure(height=min(330, max(70, len(backups) * 62)))
        list_in = tk.Frame(scroll.inner, bg=bg)
        list_in.pack(fill="both", expand=True, padx=(0, 6))

        selected = {"rec": None}
        rows = []

        def select(rec):
            selected["rec"] = rec
            for r, rw in rows:
                try:
                    rw.configure(highlightbackground=COLORS["primary"] if r is rec else COLORS["line"])
                except tk.TclError:
                    pass

        for rec in backups:
            row = tk.Frame(
                list_in, bg=COLORS["card"], highlightthickness=1,
                highlightbackground=COLORS["line"], cursor="hand2",
            )
            row.pack(fill="x", pady=(0, 6))
            row_in = tk.Frame(row, bg=COLORS["card"])
            row_in.pack(fill="x", padx=12, pady=8)
            tk.Label(
                row_in, text=rec.get("name") or rec["created_at"], font=self.F(10, "bold"),
                bg=COLORS["card"], fg=COLORS["text"],
            ).pack(anchor="w")
            note = f" · {rec['note']}" if rec.get("note") else ""
            time_part = f"{rec['created_at']} · " if rec.get("name") else ""
            tk.Label(
                row_in,
                text=f"{time_part}{_human_size(rec['size'])} · 注册表项 {len(rec.get('included_keys') or [])} 个{note} · {rec['filename']}",
                font=self.F(9), bg=COLORS["card"], fg=COLORS["sub"],
            ).pack(anchor="w", pady=(2, 0))

            def bind_click(w, r=rec):
                w.bind("<Button-1>", lambda e: select(r))
                for ch in w.winfo_children():
                    bind_click(ch)

            bind_click(row)
            rows.append((rec, row))

        btns = tk.Frame(wrap, bg=bg)
        btns.pack(fill="x", pady=(12, 0))

        def confirm():
            rec = selected["rec"]
            if rec is None:
                messagebox.showwarning("未选择备份", "请先点击选择一条备份记录。", parent=dlg)
                return
            dlg.destroy()
            self.on_restore_click(rec)

        self.make_button(btns, "恢复所选", confirm, kind="primary", size=10, bold=True, padx=18, pady=6).pack(side="right")
        self.make_button(btns, "取消", dlg.destroy, kind="outline", size=10, padx=16, pady=6).pack(side="right", padx=(0, 8))

        dlg.update_idletasks()
        w = 620
        h = 220 + scroll.canvas.winfo_reqheight()
        rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
        rw, rh = self.root.winfo_width(), self.root.winfo_height()
        dlg.geometry(f"{w}x{h}+{rx + max(0, (rw - w) // 2)}+{ry + max(0, (rh - h) // 2)}")
        dlg.grab_set()
        dlg.focus_set()

    # ------------------------------------------------------------ 微调备份

    def on_open_fine_tune(self):
        if self.busy or self.current_category is None:
            return
        cat = self.current_category
        if not cat.get("tunable"):
            return
        self.open_fine_tune_dialog(cat)

    def open_fine_tune_dialog(self, cat: dict):
        bg = COLORS["bg"]
        items = list_tunable_items(cat)
        saved = get_saved_fine_tune(cat["id"])
        state = {}
        for it in items:
            state[it["path"]] = True if saved is None else (it["path"] in saved)

        dlg = tk.Toplevel(self.root)
        dlg.title(f"微调备份 · {cat['name']}")
        dlg.configure(bg=bg)
        dlg.transient(self.root)
        wrap = tk.Frame(dlg, bg=bg)
        wrap.pack(fill="both", expand=True, padx=22, pady=16)

        # 最上方：搜索框
        kw_placeholder = "搜索要备份的项…"
        kw_state = {"placeholder": True}
        keyword_var = tk.StringVar(value=kw_placeholder)

        search_wrap = tk.Frame(
            wrap, bg=COLORS["card"], highlightthickness=1,
            highlightbackground=COLORS["line"], highlightcolor=COLORS["primary"],
        )
        search_wrap.pack(fill="x")
        search_icon = tk.Label(
            search_wrap, text="🔍", font=self.F(10), bg=COLORS["card"], fg=COLORS["sub"],
            padx=10, pady=8, cursor="hand2",
        )
        search_icon.pack(side="left")
        search_entry = tk.Entry(
            search_wrap, textvariable=keyword_var, font=self.F(10), bg=COLORS["card"],
            fg=COLORS["muted"], relief="flat", bd=0, insertbackground=COLORS["text"],
        )
        search_entry.pack(side="left", fill="x", expand=True, padx=(4, 12), pady=8)

        info_row = tk.Frame(wrap, bg=bg)
        info_row.pack(fill="x", pady=(12, 8))
        tk.Label(
            info_row, text="勾选要包含在备份里的内容；取消勾选的项以后备份和还原都不会影响它。",
            font=self.F(9), bg=bg, fg=COLORS["sub"], anchor="w", justify="left",
        ).pack(side="left")
        count_lbl = tk.Label(info_row, text="", font=self.F(9, "bold"), bg=bg, fg=COLORS["primary"])
        count_lbl.pack(side="right")

        # 列表用 Canvas 自绘（扩展名可能有几百项，逐行建控件会卡顿）
        list_wrap = tk.Frame(wrap, bg=bg)
        list_wrap.pack(fill="both", expand=True)
        list_canvas = tk.Canvas(
            list_wrap, bg=COLORS["card"], highlightthickness=1, bd=0,
            highlightbackground=COLORS["line"], yscrollincrement=24, cursor="hand2",
        )
        list_vsb = ttk.Scrollbar(list_wrap, orient="vertical", command=list_canvas.yview)
        list_canvas.configure(yscrollcommand=list_vsb.set)
        list_vsb.pack(side="right", fill="y")
        list_canvas.pack(side="left", fill="both", expand=True)

        row_h = 40
        font_row = tkfont.Font(family=self.family, size=10)
        font_group = tkfont.Font(family=self.family, size=8)
        font_check = tkfont.Font(family=self.family, size=9, weight="bold")
        visible_items = []
        row_marks = {}
        last_width = {"w": 0}

        def update_count():
            checked = sum(1 for v in state.values() if v)
            try:
                count_lbl.configure(text=f"已勾选 {checked} / {len(items)} 项")
            except tk.TclError:
                pass

        def redraw():
            try:
                width = max(list_canvas.winfo_width(), 480)
            except tk.TclError:
                return
            last_width["w"] = width
            row_marks.clear()
            list_canvas.delete("all")
            if not visible_items:
                kw = "" if kw_state["placeholder"] else keyword_var.get().strip()
                msg = "没有找到匹配的内容" if kw else "当前系统里没有找到可微调的项"
                list_canvas.create_text(
                    width // 2, 110, text=msg, font=font_row, fill=COLORS["sub"], anchor="center",
                )
                list_canvas.configure(scrollregion=(0, 0, width, 200))
                return
            for idx, it in enumerate(visible_items):
                y0 = idx * row_h
                yc = y0 + row_h // 2
                exists = it.get("exists", True)
                checked = state[it["path"]]
                list_canvas.create_line(12, y0 + row_h, width - 12, y0 + row_h, fill="#EEF1F6")
                display_name = it["label"] if exists else it["label"] + "（当前系统不存在）"
                list_canvas.create_text(
                    14, yc, text=display_name, anchor="w", font=font_row,
                    fill=COLORS["text"] if exists else COLORS["muted"],
                )
                list_canvas.create_text(
                    width - 58, yc, text=it["group"], anchor="e", font=font_group, fill=COLORS["muted"],
                )
                box_l, box_t = width - 42, yc - 9
                rect_id = list_canvas.create_rectangle(
                    box_l, box_t, box_l + 18, box_t + 18,
                    fill=COLORS["primary"] if checked else "#FFFFFF",
                    outline=COLORS["primary"] if checked else "#C9CFDB", width=1,
                )
                mark_id = list_canvas.create_text(
                    box_l + 9, yc, text="✓" if checked else "",
                    font=font_check, fill="#FFFFFF", anchor="center",
                )
                row_marks[it["path"]] = (rect_id, mark_id)
            list_canvas.configure(scrollregion=(0, 0, width, len(visible_items) * row_h + 4))

        def refresh_list(*_args):
            kw = "" if kw_state["placeholder"] else keyword_var.get().strip().lower()
            visible_items.clear()
            for it in items:
                if kw and kw not in it["label"].lower() and kw not in it["group"].lower():
                    continue
                visible_items.append(it)
            try:
                list_canvas.yview_moveto(0)
            except tk.TclError:
                pass
            redraw()
            update_count()

        def on_canvas_resize(event):
            if abs(event.width - last_width["w"]) > 2:
                redraw()

        def on_canvas_click(event):
            try:
                y = list_canvas.canvasy(event.y)
            except tk.TclError:
                return
            idx = int(y // row_h)
            if 0 <= idx < len(visible_items):
                path = visible_items[idx]["path"]
                state[path] = not state[path]
                checked = state[path]
                ids = row_marks.get(path)
                if ids:
                    rect_id, mark_id = ids
                    list_canvas.itemconfigure(
                        rect_id,
                        fill=COLORS["primary"] if checked else "#FFFFFF",
                        outline=COLORS["primary"] if checked else "#C9CFDB",
                    )
                    list_canvas.itemconfigure(mark_id, text="✓" if checked else "")
                update_count()

        list_canvas.bind("<Configure>", on_canvas_resize)
        list_canvas.bind("<Button-1>", on_canvas_click)

        def on_key_change(*_args):
            if kw_state["placeholder"]:
                return
            refresh_list()

        keyword_var.trace_add("write", on_key_change)

        def kw_focus_in(_e=None):
            if kw_state["placeholder"]:
                kw_state["placeholder"] = False
                keyword_var.set("")
                search_entry.configure(fg=COLORS["text"])

        def kw_focus_out(_e=None):
            try:
                if not keyword_var.get().strip():
                    kw_state["placeholder"] = True
                    keyword_var.set(kw_placeholder)
                    search_entry.configure(fg=COLORS["muted"])
            except tk.TclError:
                pass

        search_entry.bind("<FocusIn>", kw_focus_in)
        search_entry.bind("<FocusOut>", kw_focus_out)
        search_wrap.bind("<Button-1>", lambda e: search_entry.focus_set())
        search_icon.bind("<Button-1>", lambda e: search_entry.focus_set())

        refresh_list()

        # 底部：左下角「保存」及其上方一行小字，右下角「应用」
        bottom = tk.Frame(wrap, bg=bg)
        bottom.pack(fill="x", pady=(12, 0))
        left_box = tk.Frame(bottom, bg=bg)
        left_box.pack(side="left")
        tk.Label(
            left_box, text="保存了之后，以后也只备份当前内容；应用了之后，仅这一次备份当前内容。",
            font=self.F(8), bg=bg, fg=COLORS["sub"], anchor="w",
        ).pack(anchor="w", pady=(0, 6))
        right_box = tk.Frame(bottom, bg=bg)
        right_box.pack(side="right", fill="y")

        def current_selection():
            return [it["path"] for it in items if state[it["path"]]]

        def on_save():
            selected = current_selection()
            if not selected:
                messagebox.showwarning("未勾选内容", "请至少勾选一项要备份的内容。", parent=dlg)
                return
            try:
                set_saved_fine_tune(cat["id"], selected)
            except Exception as exc:
                messagebox.showerror("保存失败", f"保存微调设置失败：\n{exc}", parent=dlg)
                return
            dlg.destroy()
            self.show_detail(cat, tab="backup")
            self.on_create_backup(keys=[{"path": p, "replace": True} for p in selected])

        def on_apply():
            selected = current_selection()
            if not selected:
                messagebox.showwarning("未勾选内容", "请至少勾选一项要备份的内容。", parent=dlg)
                return
            dlg.destroy()
            self.on_create_backup(keys=[{"path": p, "replace": True} for p in selected])

        self.make_button(left_box, "保存", on_save, kind="outline", size=10, bold=True, padx=22, pady=6).pack(side="left")
        self.make_button(right_box, "应用", on_apply, kind="primary", size=10, bold=True, padx=26, pady=6).pack(side="bottom")

        dlg.update_idletasks()
        w = 640
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        h = min(640, max(480, sh - 140))
        rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
        rw, rh = self.root.winfo_width(), self.root.winfo_height()
        x = max(0, min(rx + max(0, (rw - w) // 2), sw - w))
        y = max(0, min(ry + max(0, (rh - h) // 2), sh - h - 40))
        dlg.geometry(f"{w}x{h}+{x}+{y}")
        dlg.grab_set()
        dlg.focus_set()

    def on_restart_explorer(self, silent_success=False):
        if self.busy:
            return
        self._set_busy(True, "正在重启资源管理器…")

        def work():
            return restart_explorer()

        def done(result):
            self._set_busy(False)
            if isinstance(result, Exception):
                messagebox.showerror("重启失败", f"重启资源管理器失败：\n{result}", parent=self.root)
                return
            ok, msg = result
            if ok:
                if not silent_success:
                    messagebox.showinfo("完成", "资源管理器已重启，注册表改动应当已经生效。", parent=self.root)
            else:
                messagebox.showwarning("提示", msg, parent=self.root)

        self._run_background(work, done)

    def on_add_tag(self):
        if self.busy or self.current_category is None:
            return
        cat = self.current_category
        existing = {t.lower() for t in get_all_tags(cat)}
        tag = simpledialog.askstring(
            "添加标签",
            "输入新的标签名称（搜索时可以用它找到这个功能）：",
            parent=self.root,
        )
        if tag is None:
            return
        tag = tag.strip().lstrip("#").strip()
        if not tag:
            messagebox.showwarning("标签无效", "标签不能为空。", parent=self.root)
            return
        if len(tag) > 16:
            messagebox.showwarning("标签太长", "标签最多 16 个字。", parent=self.root)
            return
        if any(ch in tag for ch in '\\/:*?"<>|'):
            messagebox.showwarning("标签无效", '标签里不能包含 \\ / : * ? " < > | 这些字符。', parent=self.root)
            return
        if tag.lower() in existing:
            messagebox.showinfo("标签已存在", f"已经有一个同名标签了：#{tag}", parent=self.root)
            return
        add_custom_tag(cat["id"], tag)
        self.show_detail(cat, tab=self.active_tab)

    def on_remove_tag(self, tag: str):
        if self.busy or self.current_category is None:
            return
        cat = self.current_category
        remove_custom_tag(cat["id"], tag)
        self.show_detail(cat, tab=self.active_tab)


# ============================================================ 自检（--selftest）


def run_selftest() -> bool:
    """在本机用临时注册表项跑一遍 备份 → 修改 → 恢复 → 历史记录 → 删除 流程。"""
    if os.name != "nt":
        print("仅支持 Windows 系统")
        return False
    test_key = r"HKCU\Software\RegBackupTool_SelfTest"
    test_cat = {
        "id": "_selftest",
        "name": "_selftest",
        "icon": "🧪",
        "accent": "#3B6FF6",
        "soft": "#EAF1FF",
        "summary": "自检",
        "description": "自检",
        "default_tags": ["测试"],
        "keys": [{"path": test_key, "replace": True}],
        "restart_explorer": False,
    }
    tun_cat = {
        "id": "_selftest_tun",
        "name": "_selftest_tun",
        "icon": "🧪",
        "accent": "#16A34A",
        "soft": "#E7F7EC",
        "summary": "微调自检",
        "description": "微调自检",
        "default_tags": ["测试"],
        "keys": [],
        "tunable": [{"root": test_key, "title": "测试子项"}],
        "restart_explorer": False,
    }
    extra_k1 = r"HKCU\Software\RegBackupTool_SelfTest_K1"
    extra_k2 = r"HKCU\Software\RegBackupTool_SelfTest_K2"
    cat_b = dict(test_cat, id="_selftest_b", keys=[
        {"path": extra_k1, "replace": True},
        {"path": extra_k2, "replace": True},
    ])
    ok = False
    test_dir = get_category_dir(test_cat)
    tun_dir = get_category_dir(tun_cat)
    b_dir = get_category_dir(cat_b)
    try:
        run_reg(["delete", test_key, "/f"])
        run_reg(["delete", extra_k1, "/f"])
        run_reg(["delete", extra_k2, "/f"])
        for d in (test_dir, tun_dir, b_dir):
            if d.exists():
                shutil.rmtree(d, ignore_errors=True)

        # 1. 建立测试键
        code, _out, err = run_reg(["add", test_key, "/v", "value", "/t", "REG_SZ", "/d", "hello-1", "/f"])
        assert code == 0, f"reg add 失败：{err}"

        # 2. 备份（带名称）
        b1 = create_backup(test_cat, name="我的第一个备份")
        assert b1["file"].exists() and b1["file"].stat().st_size > 0, "备份文件未生成"
        assert b1.get("name") == "我的第一个备份", "备份名称未记录"
        _listed = list_backups(test_cat)
        assert _listed and _listed[0].get("name") == "我的第一个备份", "备份列表未读出名称"

        # 3. 修改值
        code, _out, err = run_reg(["add", test_key, "/v", "value", "/t", "REG_SZ", "/d", "hello-2", "/f"])
        assert code == 0, f"修改测试键失败：{err}"
        _code, out, _err = run_reg(["query", test_key, "/v", "value"])
        assert "hello-2" in out, f"测试值未修改成功：{out}"

        # 4. 恢复（先删除再导入，验证整体还原）
        auto = restore_backup(test_cat, b1["file"])
        assert auto is not None and auto["file"].exists(), "恢复前自动备份未生成"
        _code, out, _err = run_reg(["query", test_key, "/v", "value"])
        assert "hello-1" in out, f"恢复失败，当前值：{out}"

        # 4b. 整键当前已不存在时也能从有效备份恢复（恢复前备份无需导出已缺失的键）
        code, _out, _err = run_reg(["delete", test_key, "/f"])
        assert code == 0, "预删测试键失败"
        auto_miss = restore_backup(test_cat, b1["file"])
        assert auto_miss is None, "全部待替换键原先不存在时不应产生恢复前备份文件"
        _code, out, _err = run_reg(["query", test_key, "/v", "value"])
        assert "hello-1" in out, f"缺失整键未能从备份恢复：{out}"

        # 4c. 多键分类只缺一键：现存键正常做恢复前备份，缺失键直接重建
        run_reg(["add", extra_k1, "/v", "v", "/t", "REG_SZ", "/d", "k1-a", "/f"])
        run_reg(["add", extra_k2, "/v", "v", "/t", "REG_SZ", "/d", "k2-a", "/f"])
        b_multi = create_backup(cat_b, name="双键备份")
        run_reg(["delete", extra_k2, "/f"])
        run_reg(["add", extra_k1, "/v", "v", "/t", "REG_SZ", "/d", "k1-b", "/f"])
        auto_b = restore_backup(cat_b, b_multi["file"])
        assert isinstance(auto_b, dict) and auto_b["file"].exists(), "部分缺失时仍应为现存键生成恢复前备份"
        assert extra_k2 in (auto_b.get("missing_keys") or []), f"缺失键未记入 missing_keys：{auto_b}"
        assert not (auto_b.get("skipped_keys") or []), f"缺失键不应混入 skipped_keys：{auto_b}"
        _c, out_k1, _e = run_reg(["query", extra_k1, "/v", "v"])
        _c, out_k2, _e = run_reg(["query", extra_k2, "/v", "v"])
        assert "k1-a" in out_k1 and "k2-a" in out_k2, f"部分缺失恢复结果错误：{out_k1} / {out_k2}"

        # 5. 恢复历史
        append_history(test_cat, {"time": "selftest", "backup": b1["filename"], "result": "成功"})
        hist = load_history(test_cat)
        assert hist and hist[0]["result"] == "成功", "恢复历史记录失败"

        # 6. 删除备份
        delete_backup(b1["file"])
        assert not b1["file"].exists(), "删除备份文件失败"
        backups = list_backups(test_cat)
        assert any(b["filename"] == auto["filename"] for b in backups), "备份列表读取异常"

        # 7. 标签读写
        assert add_custom_tag("_selftest", "临时标签")
        assert "临时标签" in get_custom_tags("_selftest")
        assert category_matches({**test_cat, "name": "自检"}, "临时标签")
        remove_custom_tag("_selftest", "临时标签")
        assert "临时标签" not in get_custom_tags("_selftest")

        # 8. 微调备份：在测试键下建两个子项，只勾选 sub1
        code, _out, err = run_reg(["add", test_key + r"\sub1", "/v", "v", "/t", "REG_SZ", "/d", "sub1-a", "/f"])
        assert code == 0, f"reg add sub1 失败：{err}"
        code, _out, err = run_reg(["add", test_key + r"\sub2", "/v", "v", "/t", "REG_SZ", "/d", "sub2-a", "/f"])
        assert code == 0, f"reg add sub2 失败：{err}"
        items = list_tunable_items(tun_cat)
        paths = {it["label"]: it["path"] for it in items if it.get("exists", True)}
        assert "sub1" in paths and "sub2" in paths, f"微调列表异常：{items}"
        sub1_path, sub2_path = paths["sub1"], paths["sub2"]

        # 保存微调：只勾选 sub1，以后默认也只备份 sub1
        set_saved_fine_tune(tun_cat["id"], [sub1_path])
        assert get_saved_fine_tune(tun_cat["id"]) == [sub1_path], "微调设置保存失败"
        resolved = resolve_backup_keys(tun_cat)
        assert [k["path"] for k in resolved] == [sub1_path], f"微调解析异常：{resolved}"
        bt = create_backup(tun_cat, name="只备份sub1")
        meta_t = load_backup_meta(bt["file"])
        assert meta_t.get("included_keys") == [sub1_path], f"微调备份内容异常：{meta_t.get('included_keys')}"
        assert meta_t.get("replace_keys") == [sub1_path], "微调 replace_keys 异常"

        # 应用（仅本次）：只勾选 sub2 备份，不改动已保存的微调设置
        keys_once = resolve_backup_keys(tun_cat, selection=[sub2_path])
        bt2 = create_backup(tun_cat, name="仅本次sub2", keys=keys_once)
        meta_t2 = load_backup_meta(bt2["file"])
        assert meta_t2.get("included_keys") == [sub2_path], f"仅本次备份内容异常：{meta_t2.get('included_keys')}"
        assert get_saved_fine_tune(tun_cat["id"]) == [sub1_path], "应用不应改动已保存的微调设置"

        # 修改 sub1 / sub2 后，用只含 sub1 的备份恢复：sub1 还原，未勾选的 sub2 不受影响
        run_reg(["add", test_key + r"\sub1", "/v", "v", "/t", "REG_SZ", "/d", "sub1-b", "/f"])
        run_reg(["add", test_key + r"\sub2", "/v", "v", "/t", "REG_SZ", "/d", "sub2-b", "/f"])
        restore_backup(tun_cat, bt["file"])
        _c, out1, _e = run_reg(["query", test_key + r"\sub1", "/v", "v"])
        _c, out2, _e = run_reg(["query", test_key + r"\sub2", "/v", "v"])
        assert "sub1-a" in out1, f"微调恢复 sub1 失败：{out1}"
        assert "sub2-b" in out2, f"微调恢复不应影响未勾选的 sub2：{out2}"

        # 9. UserChoice 受保护项检测 + 管理员任务脚本（直接调用任务函数验证，不触发 UAC）
        with tempfile.TemporaryDirectory(prefix="regbackup_selftest_") as td:
            plain_reg = Path(td) / "plain.reg"
            plain_reg.write_bytes(
                b"\xff\xfe"
                + (
                    "Windows Registry Editor Version 5.00\r\n\r\n"
                    "[HKEY_CURRENT_USER\\Software\\RegBackupTool_SelfTest\\sub1]\r\n"
                    "\"v\"=\"sub1-b\"\r\n"
                ).encode("utf-16-le")
            )
            assert restore_requires_admin([], plain_reg) is False, "普通备份不应要求管理员权限"
            uchoice_reg = Path(td) / "uchoice.reg"
            uchoice_reg.write_bytes(
                b"\xff\xfe"
                + (
                    "Windows Registry Editor Version 5.00\r\n\r\n"
                    "[HKEY_CURRENT_USER\\Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\FileExts\\.rbptest\\UserChoice]\r\n"
                    "\"ProgId\"=\"Test.ProgId\"\r\n"
                ).encode("utf-16-le")
            )
            assert restore_requires_admin([], uchoice_reg) is True, "UserChoice 备份应要求管理员权限"
            # 管理员任务脚本：先删除 sub2，再导入 plain_reg（含 sub1）
            result_path = Path(td) / "result.json"
            job_path = Path(td) / "job.json"
            job = {
                "replace_keys": [test_key + r"\sub2"],
                "backup": str(plain_reg),
                "rollback": "",
                "result": str(result_path),
            }
            job_path.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
            rc = run_elevated_restore_job(str(job_path))
            assert rc == 0, "管理员任务脚本导入失败"
            res = json.loads(result_path.read_text(encoding="utf-8"))
            assert res.get("import_rc") == 0, res
            _c, out1b, _e = run_reg(["query", test_key + r"\sub1", "/v", "v"])
            assert "sub1-b" in out1b, f"管理员任务脚本导入后值异常：{out1b}"
            _c, out2b, _e = run_reg(["query", test_key + r"\sub2", "/v", "v"])
            assert "sub2-b" not in out2b, f"管理员任务脚本未先删除旧项：{out2b}"

        ok = True
    except Exception as exc:
        print("自检失败：", repr(exc))
    finally:
        run_reg(["delete", test_key, "/f"])
        run_reg(["delete", extra_k1, "/f"])
        run_reg(["delete", extra_k2, "/f"])
        for d in (test_dir, tun_dir, b_dir):
            shutil.rmtree(d, ignore_errors=True)
        # 清理自检过程中写进 tags.json / fine_tune.json 的测试键
        try:
            data = load_custom_tags()
            if "_selftest" in data:
                data.pop("_selftest", None)
                save_custom_tags(data)
        except Exception:
            pass
        try:
            ft = load_fine_tune()
            if "_selftest_tun" in ft:
                ft.pop("_selftest_tun", None)
                save_fine_tune(ft)
        except Exception:
            pass
    print("SELFTEST OK" if ok else "SELFTEST FAILED")
    return ok


def main():
    args = sys.argv[1:]
    if "--_elevated_restore" in args:
        i = args.index("--_elevated_restore")
        if i + 1 < len(args):
            sys.exit(run_elevated_restore_job(args[i + 1]))
        sys.exit(2)
    if "--selftest" in args:
        sys.exit(0 if run_selftest() else 1)
    initial_open = None
    if "--open" in args:
        i = args.index("--open")
        if i + 1 < len(args):
            initial_open = args[i + 1]
    BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
    root = tk.Tk()
    App(root, initial_open=initial_open)
    root.mainloop()


if __name__ == "__main__":
    main()
