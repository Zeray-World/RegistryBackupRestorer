# -*- coding: utf-8 -*-
"""一键修复并自检：02 自动备份失败仍删键、03 缺 JSON 超范围删键、28 删键失败仍报成功。

放在项目根目录运行：python -B 一键修复.py
旧版本会幂等补齐修复后自检；已修复版本跳过修改直接自检。不写死盘符/用户名。
"""
import ast
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent
MAIN_FILE = ROOT / "main.py"

ELEV_BLOCK = '''def _is_missing_key_error(text: str) -> bool:
    """判断 reg delete 的非零返回是否仅因为目标键本来就不存在。"""
    t = (text or "").lower()
    return (
        ("unable to find" in t and "registry" in t)
        or ("not found" in t and "registry" in t)
        or ("找不到" in t and "注册表" in t)
        or ("不存在" in t and "注册表" in t)
    )


def run_elevated_restore_job(job_path: str) -> int:
    """由管理员权限的进程执行：删除 replace_keys → 导入备份；失败时导入回滚备份。
    任一待替换键删除失败即停止，绝不继续合并导入；结果写入 job["result"]。"""
    job = json.loads(Path(job_path).read_text(encoding="utf-8"))
    logs = []
    delete_failed = False
    delete_code = -1
    for key in job.get("replace_keys", []):
        code, out, err = run_reg(["delete", key, "/f"], timeout=60)
        logs.append(f"delete {key} -> {code} {(err or out).strip()}")
        if code != 0 and not _is_missing_key_error(f"{out}\\n{err}"):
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
    rollback = job.get("rollback")
    if import_rc != 0 and rollback and Path(rollback).exists():
        rcode, rout, rerr = run_reg(["import", rollback], timeout=180)
        rollback_rc = rcode
        logs.append(f"rollback -> {rcode} {(rerr or rout).strip()}")
    result = {
        "import_rc": import_rc,
        "rollback_rc": rollback_rc,
        "delete_failed": delete_failed,
        "log": "\\n".join(logs),
    }
    try:
        Path(job["result"]).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return 0 if (import_rc == 0 and not delete_failed) else 1
'''

RESTORE_BLOCK = '''_HIVE_ALIASES = {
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
    for raw in re.findall(r"(?m)^\\s*\\[([^\\]]+)\\]\\s*$", text):
        path = raw.strip()
        if path.startswith("-"):
            continue
        hive, sep, rest = path.partition("\\\\")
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
        hive, sep, rest = p.partition("\\\\")
        return (_HIVE_ALIASES.get(hive.lower(), hive.lower()) + sep + rest).lower()

    replace_keys = []
    for p in candidates:
        sp = _short_path(p)
        if sections and sp not in sections:
            continue
        if included_set is not None and p.lower() not in included_set:
            continue
        replace_keys.append(p)

    # 1. 恢复前自动备份当前状态（备份范围与本次要恢复的项保持一致）
    auto = None
    auto_keys = [{"path": p, "replace": True} for p in replace_keys] if replace_keys else None
    try:
        auto = create_backup(cat, note="恢复前自动备份", keys=auto_keys)
    except Exception as exc:
        if replace_keys:
            raise RestoreError(
                f"恢复前自动备份失败，已取消恢复（未删除或修改任何当前设置）：{exc}"
            ) from exc
        auto = None

    if replace_keys:
        skipped = list(auto.get("skipped_keys") or []) if isinstance(auto, dict) else []
        if not isinstance(auto, dict) or not auto.get("file") or skipped:
            detail = "、".join(str(p) for p in skipped)
            raise RestoreError(
                "恢复前自动备份不完整（部分待替换项导出失败），已取消恢复，未删除任何当前设置。"
                + (f"\\n未备份成功的项：{detail}" if detail else "")
            )

    # 2. 受 Windows 保护的 UserChoice 项无法用普通权限写入：弹 UAC 交由管理员进程一次性完成
    if restore_requires_admin(replace_keys, backup_file) and not is_elevated():
        status, log_text = _elevated_restore(replace_keys, backup_file, auto["file"] if auto else None)
        detail = (log_text or "").strip()
        if status == "ok":
            return auto
        if status == "cancelled":
            raise RestoreError("已取消管理员授权（UAC），未对注册表做任何修改。")
        if status == "timeout":
            raise RestoreError("等待管理员操作超时，请确认 UAC 提示后再试。")
        if status == "rolled_back":
            raise RestoreError("恢复未完成，已自动用恢复前的备份回滚到恢复前的状态。" + (f"\\n{detail}" if detail else ""))
        if status == "rollback_failed":
            raise RestoreError(
                "恢复未完成且自动回滚失败，请到「备份」分页手动恢复刚才的「恢复前自动备份」。"
                + (f"\\n{detail}" if detail else "")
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
        if code != 0 and not _is_missing_key_error(f"{out}\\n{err}"):
            failed_key = key
            failed_detail = (err or out or "").strip() or f"返回码 {code}"
            break
        if code == 0:
            deleted_any = True

    if failed_key is not None:
        rollback_msg = ""
        if deleted_any and auto is not None and auto.get("file"):
            rcode, _o, _r = run_reg(["import", str(auto["file"])], timeout=120)
            rollback_msg = ("已自动用恢复前的备份回滚到恢复前的状态。" if rcode == 0
                            else "自动回滚失败，请手动恢复刚才的「恢复前自动备份」。")
        raise RestoreError(
            f"删除待替换的注册表项失败，已中止恢复且未合并导入备份：{failed_key}（{failed_detail}）。"
            + (f"\\n{rollback_msg}" if rollback_msg else "")
        )

    # 4. 导入备份文件
    code, out, err = run_reg(["import", str(backup_file)], timeout=120)
    if code != 0:
        detail = (err or out or "").strip() or f"返回码 {code}"
        rollback_msg = ""
        if auto is not None:
            rcode, _o, _r = run_reg(["import", str(auto["file"])], timeout=120)
            if rcode == 0:
                rollback_msg = "已自动用恢复前的备份回滚到恢复前的状态。"
            else:
                rollback_msg = "自动回滚失败，请到「备份」分页手动恢复刚才的「恢复前自动备份」。"
        raise RestoreError(f"注册表导入失败：{detail}\\n{rollback_msg}".strip())

    return auto
'''


def _replace_func_span(src, name, replacement):
    tree = ast.parse(src)
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name]
    if len(nodes) != 1:
        raise RuntimeError(f"函数 {name} 匹配数量异常：{len(nodes)}")
    n = nodes[0]
    lines = src.splitlines(keepends=True)
    return "".join(lines[:n.lineno - 1]) + replacement.rstrip("\n") + "\n\n\n" + "".join(lines[n.end_lineno:])


def apply_fixes():
    src = MAIN_FILE.read_text(encoding="utf-8")
    changed = []

    if not ("def _is_missing_key_error(" in src and '"delete_failed": delete_failed' in src):
        src = _replace_func_span(src, "run_elevated_restore_job", ELEV_BLOCK)
        changed.append("提权任务删除结果检查")

    old_map = (
        '        import_rc = data.get("import_rc", -1)\n'
        '        rollback_rc = data.get("rollback_rc", -1)\n'
        '        log_text = data.get("log", "")\n'
        '        if import_rc == 0:\n'
    )
    new_map = (
        '        import_rc = data.get("import_rc", -1)\n'
        '        rollback_rc = data.get("rollback_rc", -1)\n'
        '        delete_failed = bool(data.get("delete_failed", False))\n'
        '        log_text = data.get("log", "")\n'
        '        if import_rc == 0 and not delete_failed:\n'
    )
    if new_map not in src:
        if src.count(old_map) != 1:
            raise RuntimeError("提权结果映射锚点未匹配，未改动")
        src = src.replace(old_map, new_map, 1)
        changed.append("提权返回状态映射")

    if "def _reg_section_keys(" not in src:
        src = _replace_func_span(src, "restore_backup", RESTORE_BLOCK)
        changed.append("恢复范围收窄与回滚保护")

    ast.parse(src)
    if changed:
        MAIN_FILE.write_text(src, encoding="utf-8")
        print("[一键修复] 已应用：" + "、".join(changed))
    else:
        print("[一键修复] 三处修复均已存在，跳过修改")


def _load_main():
    spec = importlib.util.spec_from_file_location("_rbr_check", str(MAIN_FILE))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_checks():
    m = _load_main()
    cat = next(c for c in m.CATEGORIES if c["id"] == "startup")
    run_k = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run"
    runonce_k = r"HKCU\Software\Microsoft\Windows\CurrentVersion\RunOnce"
    sar_k = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"

    old_run_reg = m.run_reg
    old_create_backup = m.create_backup
    old_requires_admin = m.restore_requires_admin
    old_elevated = m.is_elevated

    def write_reg(path: Path, keys, values=True):
        body = "Windows Registry Editor Version 5.00\r\n\r\n"
        for i, k in enumerate(keys):
            hk = "HKEY_CURRENT_USER\\" + k.split("\\", 1)[1] if k.lower().startswith("hkcu\\") else k
            body += f"[{hk}]\r\n" + (f'"v{i}"="x"\r\n' if values else "") + "\r\n"
        path.write_bytes(b"\xff\xfe" + body.encode("utf-16-le"))

    try:
        m.restore_requires_admin = lambda *_a: False
        m.is_elevated = lambda: False

        with tempfile.TemporaryDirectory(prefix="rbr_fix_check_") as td:
            root = Path(td)
            auto_file = root / "auto.reg"
            write_reg(auto_file, [run_k])

            # ── 02：自动备份抛错 / 部分导出 skipped_keys -> 零删除零导入 ──
            reg02 = root / "case02.reg"
            write_reg(reg02, [run_k])
            m._meta_path(reg02).write_text(
                json.dumps({"replace_keys": [run_k], "included_keys": [run_k]}), encoding="utf-8")
            for mode in ("raise", "partial"):
                calls = []
                m.run_reg = lambda args, timeout=120, _c=calls: (_c.append(args) or (0, "", ""))
                if mode == "raise":
                    def bad_backup(*_a, **_k):
                        raise PermissionError("备份目录不可写")
                    m.create_backup = bad_backup
                else:
                    m.create_backup = lambda *_a, **_k: {"file": auto_file, "skipped_keys": [run_k]}
                try:
                    m.restore_backup(cat, reg02)
                    raise AssertionError(f"02 {mode}: 不应恢复成功")
                except m.RestoreError:
                    pass
                assert calls == [], f"02 {mode}: 自动备份失败后仍调用了 reg: {calls}"

            # 自动备份完整时正常恢复成功
            calls = []
            m.create_backup = lambda *_a, **_k: {"file": auto_file, "skipped_keys": []}
            m.run_reg = lambda args, timeout=120: (calls.append(args) or (0, "", ""))
            m.restore_backup(cat, reg02)
            assert ["delete", run_k, "/f"] in calls and ["import", str(reg02)] in calls

            # ── 03：仅含 Run 的旧备份，缺 JSON / JSON 损坏 / 完整 JSON 三组都只删 Run ──
            reg03 = root / "case03.reg"
            write_reg(reg03, [run_k])
            meta03 = m._meta_path(reg03)
            for state in ("missing", "broken", "valid"):
                if meta03.exists():
                    meta03.unlink()
                if state == "broken":
                    meta03.write_text("{bad json", encoding="utf-8")
                elif state == "valid":
                    meta03.write_text(json.dumps({"replace_keys": [run_k], "included_keys": [run_k]}), encoding="utf-8")
                calls = []
                backup_key_args = []
                def fake_bk(_cat, note="", name="", keys=None):
                    backup_key_args.append([x["path"] for x in (keys or [])])
                    return {"file": auto_file, "skipped_keys": []}
                m.create_backup = fake_bk
                m.run_reg = lambda args, timeout=120, _c=calls: (_c.append(args) or (0, "", ""))
                m.restore_backup(cat, reg03)
                deleted = [a[1] for a in calls if a[0] == "delete"]
                assert deleted == [run_k], f"03 {state}: 删除范围错误 {deleted}"
                assert backup_key_args[0] == [run_k]

            # ── 28：普通路径删除返回 1、导入若放行会返回 0 -> 必须报错且不导入备份 ──
            m.create_backup = lambda *_a, **_k: {"file": auto_file, "skipped_keys": []}
            reg28 = root / "case28.reg"
            write_reg(reg28, [run_k])
            m._meta_path(reg28).write_text(json.dumps({"replace_keys": [run_k]}), encoding="utf-8")
            calls = []
            def deny_delete(args, timeout=120):
                calls.append(args)
                if args[0] == "delete":
                    return 1, "", "ERROR: Access is denied."
                return 0, "ok", ""
            m.run_reg = deny_delete
            try:
                m.restore_backup(cat, reg28)
                raise AssertionError("28: 删除失败却正常返回")
            except m.RestoreError:
                pass
            assert ["import", str(reg28)] not in calls, f"28: 删除失败后仍合并导入 {calls}"

            # 部分键已删成功、后续键删除失败 -> 回滚自动备份且不导入目标备份
            reg28b = root / "case28b.reg"
            write_reg(reg28b, [run_k, runonce_k])
            m._meta_path(reg28b).write_text(json.dumps({"replace_keys": [run_k, runonce_k]}), encoding="utf-8")
            calls = []
            def partial_delete(args, timeout=120):
                calls.append(args)
                if args[:2] == ["delete", runonce_k]:
                    return 5, "", "Access is denied"
                return 0, "ok", ""
            m.run_reg = partial_delete
            try:
                m.restore_backup(cat, reg28b)
                raise AssertionError("28b: 部分删除失败却正常返回")
            except m.RestoreError:
                pass
            assert ["import", str(reg28b)] not in calls
            assert ["import", str(auto_file)] in calls, "部分删除后应回滚"

            # 键本来就不存在（返回码非0但提示找不到）不拦正常恢复
            m.run_reg = lambda args, timeout=120: ((1, "", "ERROR: The system was unable to find the specified registry key or value.")
                                                  if args[0] == "delete" else (0, "", ""))
            m.restore_backup(cat, reg28)

            # ── 28：提权任务删除返回 1 时不导入主备份，任务返回非 0 ──
            for with_rollback in (True, False):
                result_file = root / f"elev_result_{with_rollback}.json"
                job_file = root / f"elev_job_{with_rollback}.json"
                job = {
                    "replace_keys": [run_k],
                    "backup": str(reg28),
                    "rollback": str(auto_file) if with_rollback else "",
                    "result": str(result_file),
                }
                job_file.write_text(json.dumps(job), encoding="utf-8")
                calls = []
                def fake_elev_reg(args, timeout=120):
                    calls.append(args)
                    if args[0] == "delete":
                        return 1, "", "Access denied"
                    return 0, "", ""
                m.run_reg = fake_elev_reg
                rc = m.run_elevated_restore_job(str(job_file))
                data = json.loads(result_file.read_text(encoding="utf-8"))
                assert rc != 0 and data["import_rc"] != 0 and data["delete_failed"] is True
                assert ["import", str(reg28)] not in calls, "提权路径删除失败后仍导入了主备份"

        print("[自检通过] 02 备份失败/部分跳过零删除、03 三种元数据范围、28 普通与提权删除失败拦截全部通过")
    finally:
        m.run_reg = old_run_reg
        m.create_backup = old_create_backup
        m.restore_requires_admin = old_requires_admin
        m.is_elevated = old_elevated


if __name__ == "__main__":
    apply_fixes()
    run_checks()
