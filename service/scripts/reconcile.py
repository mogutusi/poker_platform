"""对账并持久暂停异常资金操作。不会调整用户余额或重算覆盖累计数。"""
import argparse
import asyncio
from dataclasses import asdict
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import gameconfig
from app.db.engine import check_database, make_engine, make_sessionmaker
from app.db.reconciliation import verify_and_guard


async def check(*, release: bool) -> int:
    engine = make_engine()
    try:
        await check_database(engine)
        result = await verify_and_guard(make_sessionmaker(engine), deep=True, release=release)
    finally:
        await engine.dispose()
    print(json.dumps({"mode": gameconfig.OPERATION_MODE, "ok": result.ok, **asdict(result)}))
    if result.legacy:
        print("Legacy opening balance includes funds predating wallet history.", file=sys.stderr)
    if not result.ok:
        print("Funds paused. Review balances and wallet history before release.", file=sys.stderr)
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-after-review", action="store_true",
                        help="after manual investigation, release only if the full audit passes")
    args = parser.parse_args()
    try:
        return asyncio.run(check(release=args.release_after_review))
    except Exception as exc:
        # 驱动异常文本可能包含连接信息。
        print(f"Reconciliation unavailable ({type(exc).__name__}). Check configuration and migration.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
