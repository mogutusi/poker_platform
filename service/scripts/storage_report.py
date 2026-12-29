"""运行 .venv/bin/python scripts/storage_report.py 查看项目表与索引占用。只读，不输出账户与牌局内容。"""
import asyncio
import json
import sys
from pathlib import Path

from sqlalchemy import func, select, text
from sqlmodel import SQLModel

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db.engine import make_engine, check_database
from app.db.capacity import latest_trend
from app.db.models import HandRecord, StatProgress


async def report(engine):
    if engine.dialect.name == "sqlite" and not Path(engine.url.database or "").is_file():
        raise SystemExit("请指定已有的 SQLite 库文件")
    await check_database(engine)
    async with engine.connect() as conn:
        pg = conn.dialect.name == "postgresql"
        if pg:
            await conn.execute(text("SET TRANSACTION READ ONLY"))
            await conn.execute(text("SET LOCAL statement_timeout = '10s'"))
        else:
            await conn.execute(text("PRAGMA query_only = ON"))
        data = {"engine": conn.dialect.name}
        if pg:
            sizes = await conn.execute(text("""
                SELECT relname, pg_total_relation_size(relid)
                FROM pg_stat_user_tables WHERE schemaname = current_schema()
                ORDER BY 2 DESC
            """))
            tables = {name: size for name, size in sizes if name in SQLModel.metadata.tables}
            data["table_bytes_including_indexes"] = tables
            data["bytes"] = sum(tables.values())
        else:
            pages = await conn.scalar(text("PRAGMA page_count"))
            data["bytes"] = pages * await conn.scalar(text("PRAGMA page_size"))
        data["latest_hand_id"] = await conn.scalar(select(func.max(HandRecord.id))) or 0
        data["statistics_through_id"] = await conn.scalar(
            select(StatProgress.through).where(StatProgress.id == 1)
        ) or 0
        data["trend"] = await latest_trend(conn)
        return data


async def main():
    engine = make_engine()
    try:
        print(json.dumps(await report(engine), ensure_ascii=False, indent=2))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
