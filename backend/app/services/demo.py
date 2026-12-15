"""演示数据：所有模拟数据都通过真实的解析与导入管线落库，绝不直接塞数据库。"""
from __future__ import annotations

import sys
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import SAMPLES_DIR
from ..models import AgentTask, Analysis, Favorite, Group, ImportLog, Member, Message, Report, TodoItem
from . import parsers
from .importer import apply_import

SAMPLE_DESC = {
    "demo_qq_group.txt": "QQ 导出 TXT 格式（主群 · 14 天 · 约 700 条模拟消息）",
    "demo_group_small.txt": "QQ 导出 TXT 格式（二群 · 7 天 · 较冷清，用于多群对比）",
    "sample_messages.csv": "CSV 示例（中文表头，可自动识别字段）",
    "sample_messages_en.csv": "CSV 示例（英文字段 tm/who/what，用于演示手动字段映射）",
    "sample_messages.xlsx": "Excel 示例（表头：时间 / 昵称 / 内容）",
    "demo_archive.zip": "ZIP 压缩包示例（内含 2 个 TXT + 1 个 CSV，自动合并）",
    "demo_unsupported.txt": "无法解析的文件示例（用于演示错误提示，请勿导入）",
}

DEMO_MAIN = "星野的深夜小酒馆·粉丝3群"
DEMO_SMALL = "星野的深夜小酒馆·二群（资料群）"


def ensure_samples() -> None:
    """缺少示例文件时自动生成（幂等）。"""
    need = ["demo_qq_group.txt", "demo_group_small.txt", "sample_messages.csv", "demo_archive.zip"]
    if all((SAMPLES_DIR / n).exists() for n in need):
        return
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
    from scripts.make_demo_data import write_samples  # type: ignore

    write_samples()


def list_samples() -> list[dict]:
    ensure_samples()
    items = []
    for p in sorted(SAMPLES_DIR.iterdir()):
        if not p.is_file():
            continue
        items.append(
            {
                "name": p.name,
                "size": f"{p.stat().st_size / 1024:.0f} KB" if p.stat().st_size > 1024 else f"{p.stat().st_size} B",
                "desc": SAMPLE_DESC.get(p.name, "示例文件"),
                "supported": p.name != "demo_unsupported.txt",
            }
        )
    return items


def _import_sample(db: Session, group: Group, filename: str) -> dict:
    path = SAMPLES_DIR / filename
    raw = path.read_bytes()
    parsed = parsers.parse_file(filename, raw)
    if not parsed.ok:
        raise RuntimeError(f"{filename} 解析失败：{parsed.error}")
    return apply_import(db, group, parsed, filename=filename, stored_path=str(path))


def load_demo_data(db: Session, force: bool = False) -> dict:
    ensure_samples()
    existing = db.scalars(select(Group).where(Group.is_demo.is_(True))).all()
    if existing and not force:
        main = next((g for g in existing if g.name == DEMO_MAIN), existing[0])
        return {
            "loaded": True,
            "reused": True,
            "groups": [
                {"id": g.id, "name": g.name, "msg_count": g.msg_count, "member_count": g.member_count}
                for g in existing
            ],
            "main_group_id": main.id,
            "message": "演示数据已存在，可直接使用。",
        }
    if existing and force:
        clear_demo_data(db)

    main = Group(
        name=DEMO_MAIN,
        description="B站 UP 主「星野」的粉丝群，模拟数据，用于演示完整分析流程。",
        platform="QQ",
        is_demo=True,
        color="#4b57d6",
    )
    small = Group(
        name=DEMO_SMALL,
        description="同一位 UP 主的资料二群，人数少、讨论偏冷清，用于演示多社群管理与对比。",
        platform="QQ",
        is_demo=True,
        color="#0ea5e9",
    )
    db.add_all([main, small])
    db.flush()

    r1 = _import_sample(db, main, "demo_qq_group.txt")
    r2 = _import_sample(db, small, "demo_group_small.txt")

    return {
        "loaded": True,
        "reused": False,
        "groups": [
            {"id": main.id, "name": main.name, "msg_count": main.msg_count, "member_count": main.member_count},
            {"id": small.id, "name": small.name, "msg_count": small.msg_count, "member_count": small.member_count},
        ],
        "main_group_id": main.id,
        "imports": [r1["message"], r2["message"]],
        "message": f"演示数据已通过真实导入管线载入：{r1['message']}",
    }


def clear_demo_data(db: Session) -> dict:
    groups = db.scalars(select(Group).where(Group.is_demo.is_(True))).all()
    ids = [g.id for g in groups]
    for gid in ids:
        analysis_ids = [a.id for a in db.scalars(select(Analysis).where(Analysis.group_id == gid)).all()]
        if analysis_ids:
            db.query(AgentTask).filter(AgentTask.analysis_id.in_(analysis_ids)).delete(synchronize_session=False)
        db.query(Message).filter(Message.group_id == gid).delete(synchronize_session=False)
        db.query(Member).filter(Member.group_id == gid).delete(synchronize_session=False)
        db.query(ImportLog).filter(ImportLog.group_id == gid).delete(synchronize_session=False)
        db.query(Analysis).filter(Analysis.group_id == gid).delete(synchronize_session=False)
        db.query(Report).filter(Report.group_id == gid).delete(synchronize_session=False)
        db.query(Favorite).filter(Favorite.group_id == gid).delete(synchronize_session=False)
        db.query(TodoItem).filter(TodoItem.group_id == gid).delete(synchronize_session=False)
    for g in groups:
        db.delete(g)
    db.commit()
    return {"ok": True, "removed": len(ids)}
