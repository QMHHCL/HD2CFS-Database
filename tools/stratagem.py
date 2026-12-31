#!/usr/bin/env python3
"""HD2CFS 战备数据维护脚本（只用 Python 标准库）。

database/stratagem_db.json 是 App 远程更新时真正读取的数据源；
根目录 stratagem_db.db 是 App 首次安装/打包时用的内置 SQLite 副本。
本脚本在 add / update / rebuild-db 后会自动从 JSON 重建这份 SQLite。

示例：
    python tools/stratagem.py check
    python tools/stratagem.py add --en "New Stratagem" --zh "新战备" \
        --icon new_stratagem --steps "↑↓→←↑" --idx 2133 --copy-icon-from shield_piercer
    python tools/stratagem.py update --id 4152 --steps "↓↑←→↓↑"
    python tools/stratagem.py rebuild-db
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path


# Windows 下重定向输出时默认可能是 GBK/cp936，这里统一用 UTF-8，箭头和中文才不会乱码。
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8")


ROOT = Path(__file__).resolve().parent.parent
DB_JSON = ROOT / "database" / "stratagem_db.json"
ICON_DIR = ROOT / "database" / "icons"
DB_SQLITE = ROOT / "stratagem_db.db"
TABLE_NAME = "stratagem_table"

# App 的箭头映射：1=上 2=下 3=左 4=右
ARROWS = {1: "↑", 2: "↓", 3: "←", 4: "→"}
ARROW_TO_INT = {
    "↑": 1, "⬆": 1, "⇧": 1, "上": 1,
    "↓": 2, "⬇": 2, "⇩": 2, "下": 2,
    "←": 3, "⬅": 3, "左": 3,
    "→": 4, "➡": 4, "右": 4,
}
LETTER_TO_INT = {"U": 1, "D": 2, "L": 3, "R": 4}


def abort(message: str) -> None:
    print(f"错误：{message}", file=sys.stderr)
    raise SystemExit(1)


def parse_steps(value: str) -> list[int]:
    """接受箭头、U/D/L/R、逗号分隔数字或 JSON 数组。"""
    text = value.strip()
    if not text:
        raise ValueError("步进序列不能为空")
    if text.startswith("["):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"步进 JSON 解析失败：{exc}") from exc
        if not isinstance(data, list):
            raise ValueError("步进 JSON 必须是数组，例如 [1,2,4,3,1]")
        steps = data
    else:
        steps = []
        for ch in text:
            if ch in " \t\r\n,[]\"'":
                continue
            if ch == "\ufe0f":  # emoji 变体选择符
                continue
            if ch in "1234":
                steps.append(int(ch))
            elif ch in "056789":
                raise ValueError("数字步进只能是 1-4（1上 2下 3左 4右）")
            elif ch in ARROW_TO_INT:
                steps.append(ARROW_TO_INT[ch])
            elif ch.upper() in LETTER_TO_INT and ch.isascii() and ch.isalpha():
                steps.append(LETTER_TO_INT[ch.upper()])
            else:
                raise ValueError(f"无法识别的步进符号：{ch!r}")
    if not steps:
        raise ValueError("步进序列不能为空")
    if len(steps) > 12:
        raise ValueError("步进数量异常（>12），请检查是否填错")
    for step in steps:
        if isinstance(step, bool) or not isinstance(step, int) or step not in ARROWS:
            raise ValueError("步进只能是 1-4（1上 2下 3左 4右）")
    return steps


def steps_text(steps: list[int]) -> str:
    return json.dumps(steps, separators=(",", ":"))


def steps_arrow_text(steps: list[int]) -> str:
    return " ".join(ARROWS[s] for s in steps)


def normalize_icon(name: str) -> str:
    n = name.strip()
    if n.lower().endswith(".svg"):
        n = n[:-4]
    if not n or "/" in n or "\\" in n or n in (".", ".."):
        raise ValueError("图标名只能是 database/icons 下的文件名（不含目录、不含 .svg）")
    return n


def load_doc() -> dict:
    try:
        return json.loads(DB_JSON.read_bytes().decode("utf-8"))
    except FileNotFoundError:
        abort(f"找不到 {DB_JSON}")
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        abort(f"{DB_JSON} 读取/解析失败：{exc}")


def rows_of(doc: dict) -> list[list]:
    return doc["objects"][0]["rows"]


def atomic_write(path: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def save_doc(doc: dict) -> None:
    # 保持上游文件格式：4 空格缩进、CRLF、无末尾换行，避免产生整文件 diff
    text = json.dumps(doc, ensure_ascii=False, indent=4).replace("\n", "\r\n")
    atomic_write(DB_JSON, text.encode("utf-8"))


def validate_doc(doc: dict, *, check_icons: bool = True, check_db: bool = False) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    objects = doc.get("objects") if isinstance(doc, dict) else None
    if not isinstance(objects, list) or len(objects) != 1 or not isinstance(objects[0], dict):
        return ["JSON 顶层必须是 objects 数组且只含一个对象"], warnings
    obj = objects[0]
    if obj.get("name") != TABLE_NAME:
        errors.append(f"objects[0].name 应为 {TABLE_NAME}")
    rows = obj.get("rows")
    if not isinstance(rows, list) or not rows:
        errors.append("objects[0].rows 必须是非空数组")
        return errors, warnings

    seen_ids: dict[int, int] = {}
    by_idx: dict[int, list[int]] = {}
    for pos, row in enumerate(rows, 1):
        tag = f"第 {pos} 行"
        if not isinstance(row, list) or len(row) != 6:
            errors.append(f"{tag}：必须是 6 个字段 [id, name, nameZh, icon, steps, idx]")
            continue
        rid, name, name_zh, icon, steps_raw, idx = row
        if isinstance(rid, bool) or not isinstance(rid, int) or rid <= 0:
            errors.append(f"{tag}：id 必须是正整数（当前 {rid!r}）")
        else:
            if rid in seen_ids:
                errors.append(f"{tag}：id={rid} 重复（首次出现在第 {seen_ids[rid]} 行）")
            else:
                seen_ids[rid] = pos
        if not isinstance(name, str) or not name.strip():
            errors.append(f"{tag}：英文名不能为空")
        if not isinstance(name_zh, str) or not name_zh.strip():
            errors.append(f"{tag}：中文名不能为空")
        if not isinstance(icon, str) or not icon.strip():
            errors.append(f"{tag}：icon 不能为空")
        else:
            if any(c in icon for c in "/\\") or ".." in icon:
                errors.append(f"{tag}：icon 只能是 database/icons 下的文件名，不含路径/扩展名（当前 {icon!r}）")
            elif check_icons and not (ICON_DIR / f"{icon}.svg").is_file():
                errors.append(f"{tag}：缺少图标 database/icons/{icon}.svg（图标字段应写不带 .svg 的文件名）")
        if not isinstance(steps_raw, str):
            errors.append(f"{tag}：steps 必须是字符串形式的 JSON 数组")
        else:
            try:
                steps = parse_steps(steps_raw)
                if json.dumps(steps, separators=(",", ":")) != steps_raw.strip():
                    warnings.append(f"{tag}：steps 不是紧凑格式，建议写成 {steps_text(steps)}")
            except ValueError as exc:
                errors.append(f"{tag}：{exc}")
        if isinstance(idx, bool) or not isinstance(idx, int) or idx < 0:
            errors.append(f"{tag}：idx 必须是非负整数（当前 {idx!r}）")
        else:
            by_idx.setdefault(idx, []).append(rid if isinstance(rid, int) else pos)

    for idx, ids in sorted(by_idx.items()):
        if len(ids) > 1:
            warnings.append(f"idx={idx} 被多条记录共用：id={ids}；App 会再按 id 升序排")

    if check_db:
        if not DB_SQLITE.is_file():
            errors.append(f"缺少内置数据库 {DB_SQLITE.name}，请运行 rebuild-db")
        else:
            try:
                con = sqlite3.connect(str(DB_SQLITE))
                try:
                    version = con.execute("PRAGMA user_version").fetchone()[0]
                    if version != 1:
                        errors.append(f"{DB_SQLITE.name} 的 user_version={version}，应为 1")
                    db_rows = con.execute(
                        "SELECT id,name,nameZh,icon,steps,idx FROM stratagem_table ORDER BY id"
                    ).fetchall()
                finally:
                    con.close()
                json_rows = sorted(
                    [(int(r[0]), r[1], r[2], r[3], r[4], int(r[5])) for r in rows],
                    key=lambda r: r[0],
                )
                if db_rows != json_rows:
                    errors.append(f"{DB_SQLITE.name} 与 JSON 不同步，请运行 rebuild-db 重建")
            except sqlite3.DatabaseError as exc:
                errors.append(f"{DB_SQLITE.name} 读取失败：{exc}")
    return errors, warnings


def rebuild_db(doc: dict) -> None:
    errors, _ = validate_doc(doc, check_icons=False, check_db=False)
    if errors:
        abort("JSON 校验失败，未重建 SQLite：\n  - " + "\n  - ".join(errors))
    obj = doc["objects"][0]
    rows = rows_of(doc)
    fd, tmp_name = tempfile.mkstemp(dir=str(ROOT), prefix=".stratagem_db.", suffix=".tmp")
    os.close(fd)
    tmp_path = Path(tmp_name)
    sidecars = [tmp_path.with_name(tmp_path.name + suffix) for suffix in ("-wal", "-shm")]
    try:
        con = sqlite3.connect(str(tmp_path))
        try:
            con.execute("PRAGMA page_size=4096")
            con.execute("PRAGMA auto_vacuum=1")
            con.execute("PRAGMA journal_mode=WAL")
            con.execute(obj["ddl"])
            con.execute("PRAGMA user_version=1")
            con.executemany(
                "INSERT INTO stratagem_table (id,name,nameZh,icon,steps,idx) VALUES (?,?,?,?,?,?)",
                [
                    (int(r[0]), str(r[1]), str(r[2]), str(r[3]), str(r[4]), int(r[5]))
                    for r in rows
                ],
            )
            con.commit()
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            con.close()

        con = sqlite3.connect(str(tmp_path))
        try:
            count = con.execute("SELECT COUNT(*) FROM stratagem_table").fetchone()[0]
            integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            con.close()
        if count != len(rows) or integrity != "ok":
            raise RuntimeError(f"重建校验失败：count={count}/{len(rows)}, integrity={integrity}")
        for sidecar in sidecars:
            sidecar.unlink(missing_ok=True)
        os.replace(tmp_path, DB_SQLITE)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        for sidecar in sidecars:
            sidecar.unlink(missing_ok=True)
        raise


def precheck(doc: dict) -> None:
    errors, _ = validate_doc(doc, check_icons=False, check_db=False)
    if errors:
        abort("当前 JSON 已有结构错误，先修复再操作：\n  - " + "\n  - ".join(errors))


def prepare_icon(icon: str, copy_from: str | None) -> Path | None:
    """返回本次新建的图标路径（调用方在失败时负责删除），无需新建则返回 None。"""
    dest = ICON_DIR / f"{icon}.svg"
    if dest.exists():
        return None
    if not copy_from:
        abort(
            f"图标不存在：{dest}\n"
            f"  请把 SVG 放到该位置（文件名必须是 {icon}.svg），"
            "或加 --copy-icon-from <现有图标名> 先复制一个现成图标占位。"
        )
    src = ICON_DIR / f"{normalize_icon(copy_from)}.svg"
    if not src.is_file():
        abort(f"--copy-icon-from 指定的源图标不存在：{src}")
    dest.write_bytes(src.read_bytes())
    return dest


def cmd_add(args: argparse.Namespace) -> None:
    doc = load_doc()
    precheck(doc)
    rows = rows_of(doc)
    try:
        en = args.en.strip()
        zh = args.zh.strip()
        if not en or not zh:
            raise ValueError("--en 和 --zh 不能为空")
        steps = parse_steps(args.steps)
        icon = normalize_icon(args.icon)
    except ValueError as exc:
        abort(str(exc))

    rid = args.id if args.id is not None else max(r[0] for r in rows) + 1
    if rid <= 0:
        abort("--id 必须是正整数")
    if any(r[0] == rid for r in rows):
        existing = next(r for r in rows if r[0] == rid)
        abort(
            f"id={rid} 已存在：{existing[1]} / {existing[2]}。"
            "换一个 id（不写 --id 会自动取最大 id+1），或改用 update 修改。"
        )
    dup_names = [r[1] for r in rows if r[1] == en or r[2] == zh]
    if dup_names:
        print(f"提示：已有同名战备 {dup_names}，仍会按新 id 添加。", file=sys.stderr)

    shifted = None
    idx = args.idx
    if idx is None:
        idx = max(r[5] for r in rows) + 1
    else:
        if idx < 0:
            abort("--idx 必须是非负整数")
        occupied = {r[5] for r in rows}
        if idx in occupied:
            # 与上游做法一致：在连续排序段内，把 idx >= 插入位置 的条目整体 +1 腾位置。
            # 只影响所在分类的连续编号段，不会动到其他分类。
            run_min = idx
            while run_min - 1 in occupied:
                run_min -= 1
            run_max = idx
            while run_max + 1 in occupied:
                run_max += 1
            for r in rows:
                if idx <= r[5] <= run_max:
                    r[5] += 1
            shifted = (run_min, run_max, idx, run_max - idx + 1)

    created_icon = None
    try:
        created_icon = prepare_icon(icon, args.copy_icon_from)
        rows.append([rid, en, zh, icon, steps_text(steps), idx])
        errors, _ = validate_doc(doc, check_icons=True, check_db=False)
        if errors:
            raise ValueError("新数据校验失败：\n  - " + "\n  - ".join(errors))
        save_doc(doc)
        rebuild_db(doc)
    except ValueError as exc:
        if created_icon:
            created_icon.unlink(missing_ok=True)
        abort(str(exc))
    except BaseException:
        if created_icon:
            created_icon.unlink(missing_ok=True)
        raise

    print(f"已添加：{en} / {zh}  (id={rid}, idx={idx})")
    print(f"  按键顺序：{steps_arrow_text(steps)}   ->   {steps_text(steps)}")
    print(f"  图标文件：database/icons/{icon}.svg")
    if args.copy_icon_from and created_icon is not None:
        print(f"  注意：图标是从 {args.copy_icon_from} 复制的占位图，记得替换成正式 SVG。")
    if shifted:
        run_min, run_max, insert_at, count = shifted
        print(
            f"  idx={idx} 原本已被占用：编号段 {run_min}..{run_max} 中从 idx={insert_at} 起的 "
            f"{count} 条旧记录 idx 已各 +1（新范围 {insert_at + 1}..{run_max + 1}）。"
        )
    print(f"  已同步更新 database/stratagem_db.json 与 stratagem_db.db，共 {len(rows)} 条。")
    print("  下一步：检查、提交并推送到你的 fork；App 记得把自定义数据库 URL 指向你发布的 index.json。")


def cmd_update(args: argparse.Namespace) -> None:
    if all(v is None for v in (args.en, args.zh, args.icon, args.steps)):
        abort("update 至少提供 --en / --zh / --icon / --steps 之一")
    doc = load_doc()
    precheck(doc)
    rows = rows_of(doc)
    row = next((r for r in rows if r[0] == args.id), None)
    if row is None:
        abort(f"找不到 id={args.id}（当前最大 id={max(r[0] for r in rows)}）")
    try:
        new_en = args.en.strip() if args.en is not None else None
        new_zh = args.zh.strip() if args.zh is not None else None
        if new_en == "" or new_zh == "":
            raise ValueError("--en / --zh 不能是空字符串")
        new_steps = parse_steps(args.steps) if args.steps is not None else None
        new_icon = normalize_icon(args.icon) if args.icon is not None else None
    except ValueError as exc:
        abort(str(exc))

    created_icon = None
    try:
        if new_icon is not None and new_icon != row[3]:
            created_icon = prepare_icon(new_icon, args.copy_icon_from)
        if new_en is not None:
            row[1] = new_en
        if new_zh is not None:
            row[2] = new_zh
        if new_icon is not None:
            row[3] = new_icon
        if new_steps is not None:
            row[4] = steps_text(new_steps)
        errors, _ = validate_doc(doc, check_icons=True, check_db=False)
        if errors:
            raise ValueError("修改后校验失败：\n  - " + "\n  - ".join(errors))
        save_doc(doc)
        rebuild_db(doc)
    except ValueError as exc:
        if created_icon:
            created_icon.unlink(missing_ok=True)
        abort(str(exc))
    except BaseException:
        if created_icon:
            created_icon.unlink(missing_ok=True)
        raise

    steps = parse_steps(row[4])
    print(f"已更新：{row[1]} / {row[2]}  (id={row[0]}, idx={row[5]} 不变)")
    print(f"  按键顺序：{steps_arrow_text(steps)}   ->   {steps_text(steps)}")
    print(f"  图标文件：database/icons/{row[3]}.svg")
    print(f"  已同步更新 database/stratagem_db.json 与 stratagem_db.db，共 {len(rows)} 条。")


def cmd_rebuild(_args: argparse.Namespace) -> None:
    doc = load_doc()
    errors, warnings = validate_doc(doc, check_icons=True, check_db=False)
    for warning in warnings:
        print(f"提示：{warning}")
    if errors:
        abort("JSON 校验失败，未重建 SQLite：\n  - " + "\n  - ".join(errors))
    rebuild_db(doc)
    print(f"已从 JSON 重建 {DB_SQLITE.name}：{len(rows_of(doc))} 条记录，user_version=1。")


def cmd_check(_args: argparse.Namespace) -> None:
    doc = load_doc()
    errors, warnings = validate_doc(doc, check_icons=True, check_db=True)
    for warning in warnings:
        print(f"提示：{warning}")
    if errors:
        print("校验失败：", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        raise SystemExit(1)
    rows = rows_of(doc)
    idx_values = sorted({r[5] for r in rows})
    runs: list[list[int]] = []
    for value in idx_values:
        if runs and value == runs[-1][1] + 1:
            runs[-1][1] = value
        else:
            runs.append([value, value])
    print(f"OK：共 {len(rows)} 条战备，id {min(r[0] for r in rows)}..{max(r[0] for r in rows)}；"
          f"图标齐全；stratagem_db.db 与 JSON 一致。")
    print("idx 连续编号段：" + "、".join(f"{a}..{b}" if a != b else str(a) for a, b in runs))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="HD2CFS 战备数据维护工具：像游戏里一样按箭头录入战备，并同步 JSON 与内置 SQLite。",
        epilog=(
            "箭头/数字映射：↑=1  ↓=2  ←=3  →=4。\n"
            "Step examples:\n"
            "  python tools/stratagem.py add --en \"New Stratagem\" --zh \"新战备\" "
            "--icon new_stratagem --steps \"↑↓→←↑\" --idx 2133 --copy-icon-from shield_piercer\n"
            "  python tools/stratagem.py add --en \"New Stratagem\" --zh \"新战备\" "
            "--icon new_stratagem --steps \"1,2,4,3,1\"   # 不写 --idx 则排到最后\n"
            "  python tools/stratagem.py update --id 4152 --steps \"↓↑←→↓↑\"\n"
            "  python tools/stratagem.py check\n"
            "  python tools/stratagem.py rebuild-db\n"
            "idx 是 App 列表里的排序号（越小越靠前）。写一个已被占用的 idx 会像上游那样，"
            "把该连续编号段内从该位置起的旧记录整体 +1。不写 --idx 则追加到列表末尾。"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_add = sub.add_parser("add", help="添加一条战备并同步 SQLite")
    p_add.add_argument("--id", type=int, default=None, help="唯一数字 id，默认取当前最大 id + 1")
    p_add.add_argument("--en", required=True, help="游戏内英文名")
    p_add.add_argument("--zh", required=True, help="中文名")
    p_add.add_argument("--icon", required=True, help="图标名，不带 .svg，对应 database/icons/<icon>.svg")
    p_add.add_argument("--steps", required=True, help="召唤按键，如 \"↑↓→←↑\" 或 \"1,2,4,3,1\"")
    p_add.add_argument("--idx", type=int, default=None, help="列表排序号/分类编号，默认追加到最后")
    p_add.add_argument("--copy-icon-from", default=None, help="新图标文件不存在时，复制哪个现有图标来占位")
    p_add.set_defaults(func=cmd_add)

    p_update = sub.add_parser("update", help="修改已有战备（按 id），并同步 SQLite")
    p_update.add_argument("--id", type=int, required=True, help="要修改的战备 id")
    p_update.add_argument("--en", default=None, help="新的英文名")
    p_update.add_argument("--zh", default=None, help="新的中文名")
    p_update.add_argument("--icon", default=None, help="新的图标名，不带 .svg")
    p_update.add_argument("--steps", default=None, help="新的召唤按键")
    p_update.add_argument("--copy-icon-from", default=None, help="新图标文件不存在时，复制哪个现有图标来占位")
    p_update.set_defaults(func=cmd_update)

    p_rebuild = sub.add_parser("rebuild-db", help="从 JSON 重建根目录 stratagem_db.db")
    p_rebuild.set_defaults(func=cmd_rebuild)

    p_check = sub.add_parser("check", help="校验 JSON、图标与 SQLite 是否一致")
    p_check.set_defaults(func=cmd_check)
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
