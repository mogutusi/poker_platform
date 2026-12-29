"""小表保存最近一段时间的采样，容量趋势无需扫描逐手记录。"""
import asyncio
import shutil
import time
from pathlib import Path

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import gameconfig
from app.db.models import CapacitySample, HandRecord

GIB = 1024 ** 3


async def low_space(path: Path) -> bool:
    usage = await asyncio.to_thread(shutil.disk_usage, path)
    return usage.free <= max(gameconfig.STORAGE_RESERVE_GIB * GIB,
                             usage.total * gameconfig.STORAGE_RESERVE_PERCENT // 100)


def trend(current: CapacitySample, previous: CapacitySample | None) -> dict:
    days = current.day - previous.day if previous else 0
    growth = (current.db_bytes - previous.db_bytes) / days if previous and days > 0 else None
    # 主机上的日志、WAL 和备份也会消耗空间，用较高的日耗量预警。
    usage = (previous.free_bytes - current.free_bytes) / days if previous and days > 0 else 0
    rate = max(growth or 0, usage)
    reserve = max(gameconfig.STORAGE_RESERVE_GIB * GIB, current.total_bytes * gameconfig.STORAGE_RESERVE_PERCENT // 100)
    days_left = int(max(0, current.free_bytes - reserve) / rate) if days >= gameconfig.STORAGE_MIN_SAMPLE_DAYS and rate > 0 else None
    return dict(day=current.day, database_bytes=current.db_bytes, host_free_bytes=current.free_bytes,
                host_reserve_bytes=reserve, window_days=days,
                database_growth_bytes_per_day=round(growth) if growth is not None else None,
                latest_hand_id=current.latest_hand_id, estimated_days_to_reserve=days_left,
                warning=current.free_bytes <= reserve or (days_left is not None and days_left <= gameconfig.STORAGE_WARNING_DAYS))


async def latest_trend(db) -> dict | None:
    table = CapacitySample.__table__
    current = (await db.execute(select(table).order_by(table.c.day.desc()).limit(1))).first()
    if not current:
        return None
    previous = (await db.execute(select(table).where(table.c.day >= current.day - gameconfig.STORAGE_WINDOW_DAYS)
                                 .order_by(table.c.day).limit(1))).first()
    return trend(current, previous)


async def sample(sm: async_sessionmaker[AsyncSession], path: Path) -> dict:
    # 只量指定目录所在文件系统。异机/异盘 PostgreSQL 必须另监控其宿主机。
    usage = await asyncio.to_thread(shutil.disk_usage, path)
    day = int(time.time() // 86400)
    async with sm.begin() as db:
        if db.get_bind().dialect.name == "postgresql":
            size = await db.scalar(text("SELECT pg_database_size(current_database())"))
        else:
            size = await db.scalar(text("PRAGMA page_count")) * await db.scalar(text("PRAGMA page_size"))
        last = await db.scalar(select(func.max(HandRecord.id))) or 0
        await db.merge(CapacitySample(day=day, db_bytes=size, free_bytes=usage.free,
                                      total_bytes=usage.total, latest_hand_id=last))
        await db.flush()
        await db.execute(delete(CapacitySample).where(CapacitySample.day <= day - gameconfig.STORAGE_KEEP_DAYS))
        return await latest_trend(db)
