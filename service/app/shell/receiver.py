# Receiver:一条连接的一生(见 connection.md「连接生命周期」):
# 登记(可能顶替)→ 起 Sender → 投 Connect → 收帧循环(收→[解密]→parse→Command 盖 origin→inbox + heartbeat)→ 退出清理。
# 帧编解按 conn.channel 分流(dispatch/GameLoop/reduce 全程不知有加密,守分层):
#   channel None → 明文文本帧 receive_text → parse(**测试接缝**;明文端点已 0086 退役,生产恒非 None);
#   channel 非 None(加密 ?sid=)→ 二进制帧 receive_bytes → channel.open(验 MAC→解密→验 seq)→ 明文 → parse(见 changes/0061)。
# FrameError(伪造/重放/损坏)= 安全信号 → 关连接(区别于「解密成功但 JSON/type 非法」的 INVALID_MESSAGE 续跑)。

import asyncio
import logging
import time
from datetime import datetime, timezone

import pydantic
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import gameconfig
from app.auth.channel import FrameError
from app.core.commands import (
    Command,
    Connect,
    PlayerAction,
    RoomCreate,
    SetBuyIn,
    SetBuyInLimits,
    SetSmallBlind,
)
from app.core.errors import Err, ErrorCode
from app.core.domain import World
from app.core.turn import check_turn
from app.shell.finance import LoadRoom
from app.shell.connection import (
    WS_CLOSE_BAD_FRAME,
    WS_CLOSE_DISPLACED,
    WS_CLOSE_UNAUTHENTICATED,
    Connection,
    ConnectionManager,
)
from app.shell.messaging import deliver_dm_catch_up, route_direct_message, route_dm_mark_read
from app.shell.inbox import CommandInbox
from app.shell.persist import WriteBuffer
from app.shell.sender import sender_loop
from app.rest.media import emote_exists
from app.shell.timer import Timer
from app.wire import client as wire_client
from app.wire.server import ErrorMessage

log = logging.getLogger(__name__)


async def _post(conn: Connection, inbox: asyncio.Queue[Command], cmd: Command) -> None:
    # 队列未满时无让出点。满时单独保留等待任务，顶替只取消尚未入队的命令。
    enqueue = inbox.offer(cmd) if isinstance(inbox, CommandInbox) else inbox.put(cmd)
    if not inbox.full():
        await enqueue
        return
    conn.blocked_put = asyncio.create_task(enqueue)
    try:
        await conn.blocked_put
    except asyncio.CancelledError:
        # Receiver 自身因关机、慢客户端等被取消时，保留原取消语义。
        if conn.receiver_task is None or conn.receiver_task.cancelling():
            raise
    finally:
        conn.blocked_put = None


async def _close_expired(conn: Connection, conns: ConnectionManager) -> None:
    """无流量时也在过期、主动退出或其他设备改密后关闭连接。"""
    session = conn.session
    assert session is not None
    while not session.revoked.is_set():
        now = time.time()
        if session.expired(now):
            break
        # 续期只把截止点向后推。原定时器醒来时重读即可，不必每个动作都创建定时任务。
        deadline = min(session.expires_at, session.absolute_expires_at)
        if not session.confirmed:
            deadline = min(deadline, session.confirm_by)
        try:
            async with asyncio.timeout(deadline - now):
                await session.revoked.wait()
        except TimeoutError:
            continue
    if conns.is_current(conn):
        if conn.blocked_put is not None:
            conn.blocked_put.cancel()
        await _close_quietly(conn.ws, code=WS_CLOSE_UNAUTHENTICATED)


async def run_receiver(
    conn: Connection,
    conns: ConnectionManager,
    inbox: "asyncio.Queue[Command]",
    timer: Timer,
    sessionmaker: async_sessionmaker[AsyncSession],
    world: World,
    persist: WriteBuffer,
) -> None:
    conn.receiver_task = asyncio.current_task()  # 供慢客户端丢弃路径 cancel 本 Receiver(0083,见 dispatch._drop_connection)
    old = conns.register(conn)  # 登记;返回被顶掉的旧连接
    if old is not None:
        await _displace(old)  # 顶替:cancel 旧 Sender + 关旧 ws,不投 Disconnect(connection.md 顶替语义)
        if not conns.is_current(conn):
            # 顶替链 A←B←C(0083 / BUG-1):上一行是 await 窗口,窗内**本连接自己**可能已被更新的连接顶掉。
            # 此时若照旧往下走,会 cancel_cleanup 抹掉占座清理表的定时项 + 投 Connect 把已 OFFLINE 的用户
            # 复活成在线;而 `_cleanup` 只回收 OFFLINE 座位,于是清理再也不触发,座位与桌上筹码永久泄漏。
            # 故就地退出:不起 Sender、不拆表、不投 Connect,也不进下面的 try——那里的 finally 会投
            # Disconnect,而顶替语义要求被顶的一方静默退出(否则会把刚上位的连接误标 OFFLINE)。
            # **这条退出路径刻意不 await**(不补一次 ws.close):顶掉我的那条已经关过我的 ws,而 return 之后
            # ws endpoint 就返回了,uvicorn 自会收掉 socket。多一个 await 只会多一个可被 cancel 打断的窗口
            # ——`dispatch._drop_connection` 恰好可能在此刻 cancel 本 Receiver,那时异常点落在 try 之外、
            # finally 一行都不跑,得靠「此刻 sender_task 仍是 None」才碰巧不泄漏。不留这种巧合。
            return
    expiry = asyncio.create_task(_close_expired(conn, conns)) if conn.session else None
    conn.sender_task = asyncio.create_task(sender_loop(conn))
    try:
        if conn.session is not None and conn.session.expired(time.time()):
            await _close_quietly(conn.ws, code=WS_CLOSE_UNAUTHENTICATED)
            return
        timer.cancel_cleanup(conn.nick)  # 重连/顶替落在占座窗口内:拆断线倒计时(0070;竞态由 reduce OFFLINE 兜)
        # 接入(reduce:dev 预置用户 no-op;重连恢复待 P1)。用 await put(背压安全),且在 try 内
        # ——即便 inbox 满/异常,finally 也会 cancel Sender + unregister,不留半初始化的泄漏连接。
        await _post(conn, inbox, Connect(origin=None, nick=conn.nick))
        if not conns.is_current(conn):
            return
        if conn.session is not None and conn.session.expired(time.time()):
            await _close_quietly(conn.ws, code=WS_CLOSE_UNAUTHENTICATED)
            return
        # 登录补收:读 DB 补发离线期间的未读私信 + 已读回执(shell 路由,不进 GameLoop;best-effort,见 changes/0040)。
        await deliver_dm_catch_up(conn, sessionmaker=sessionmaker)
        while conns.is_current(conn):
            payload = await _recv_frame(conn, conns)  # 让出点:收帧 + 按 channel 解密/取明文
            if payload is None or not conns.is_current(conn):
                break  # FrameError/会话过期 = 安全信号:关连接(finally 清理),不进业务
            if conn.session is not None:
                member = world.users.get(conn.nick)
                if conn.nick != conn.session.nickname or (member is not None and member.uid != conn.uid):
                    await _close_quietly(conn.ws, code=WS_CLOSE_UNAUTHENTICATED)
                    break
            cmd = await _frame_to_command(conn, payload, conns, persist, sessionmaker, world)
            if not conns.is_current(conn):
                break  # 读 DB 等待期间被另一连接接管
            now = time.time()
            if conn.session is not None and conn.session.expired(now):
                await _close_quietly(conn.ws, code=WS_CLOSE_UNAUTHENTICATED)
                break
            if cmd is not None:
                # 自动重连会补发 join_room，不能刷新会话。只对通过鉴权与消息入口检查的操作续期。
                if conn.session is not None and conn.channel is not None and not isinstance(cmd, LoadRoom):
                    conn.session.renew(now)
                await _post(conn, inbox, cmd)
    except Exception:
        log.info("receiver exit nick=%s", conn.nick)  # ws 断/异常 → 进 finally 清理
    finally:
        if expiry is not None:
            expiry.cancel()
        was_current = conns.is_current(conn)  # 必须在 unregister 前判:被顶替的旧连接为 False
        conns.unregister(conn)  # 只删自己
        if conn.sender_task is not None:
            conn.sender_task.cancel()
        if was_current:
            timer.disconnect(conn.nick)  # 仅当前连接断开才投，满时延迟，重连撤销尚未入队的断连


async def _recv_frame(conn: Connection, conns: ConnectionManager | None = None) -> str | bytes | None:
    # 收一帧并归一成「明文载荷(str/bytes)」交 parse:
    #   channel None → 明文文本帧,原样返回。**生产走不到**(0086 退役明文端点后唯一入口必带 channel),留作测试接缝;
    #   channel 非 None(加密)→ 会话未过期(exp 兜底强制到活连接,0070)→ 二进制帧 → channel.open
    #   (结构→验 MAC→解密→验 seq,见 auth/channel.py)→ 明文 bytes。
    # 返回 None = FrameError(伪造/重放/损坏)或会话过期:log.warning(只 reason,不含明文/密钥,脱敏红线)
    # + 关 ws + 让上层 break 关连接。
    if conn.channel is None:
        return await conn.ws.receive_text()  # 让出点
    frame = await conn.ws.receive_bytes()  # 让出点
    if conns is not None and not conns.is_current(conn):
        return None  # 顶替后旧连接的迟到帧不能推进共享信道的序号
    if conn.session is not None and conn.session.expired(time.time()):
        # 会话过期或被撤销后，拒绝继续使用原信道。
        log.warning("frame rejected nick=%s reason=session_expired", conn.nick)
        try:
            await conn.ws.close(code=WS_CLOSE_UNAUTHENTICATED)  # 同握手拒码:须重新登录换会话
        except Exception:
            pass
        return None
    try:
        return conn.channel.open(frame)
    except FrameError as e:
        log.warning("frame rejected nick=%s reason=%s", conn.nick, e.reason)
        try:
            await conn.ws.close(code=WS_CLOSE_BAD_FRAME)  # 拒帧即关连接(安全信号);close 幂等失败无害
        except Exception:
            pass
        return None


async def _frame_to_command(
    conn: Connection,
    raw: str | bytes,
    conns: ConnectionManager,
    persist: WriteBuffer,
    sessionmaker: async_sessionmaker[AsyncSession],
    world: World,
) -> Command | None:
    # 明文帧 → Command:解析失败(非法 JSON / 未知 type / 字段不合法)直接回发 ErrorMessage(error.md),不进 reduce。
    try:
        msg = wire_client.parse(raw)
    except pydantic.ValidationError as e:
        detail = str(e)[: gameconfig.ERROR_DETAIL_MAX_LEN]
        conn.outbound.put_nowait(ErrorMessage.from_err(Err(ErrorCode.INVALID_MESSAGE, detail)))
        return None
    if isinstance(msg, wire_client.PlayerAction):
        # 拒绝明显过期的回合和抢操作。排队期间可能推进，reduce 仍须独立校验。
        cmd = wire_client.to_command(msg, origin=conn.nick, now=datetime.now(timezone.utc))
        assert isinstance(cmd, PlayerAction)
        user = world.users.get(conn.nick)
        room = user.room if user is not None else None
        err = check_turn(room, world.rooms.get(room) if room is not None else None, cmd)
        if err is not None:
            conn.outbound.put_nowait(ErrorMessage.from_err(err, rejected_turn_id=cmd.turn_id))
            return None
        return cmd
    if isinstance(msg, wire_client.JoinRoom):
        allowed = gameconfig.config.allowed_rooms
        if allowed and msg.room not in allowed:
            conn.outbound.put_nowait(ErrorMessage.from_err(Err(ErrorCode.TABLE_CLOSED, "该牌桌未开放")))
            return None
        return _build_join(conn, msg, sessionmaker)
    if isinstance(msg, wire_client.SendEmote):
        # 表情限速(0126):过了才进 reduce
        if conn.emote_bucket is None or not conn.emote_bucket.try_consume(time.monotonic()):
            conn.outbound.put_nowait(ErrorMessage.from_err(Err(ErrorCode.RATE_LIMITED, "表情发得太快,歇一下")))
            return None
        if not await emote_exists(sessionmaker, msg.emote):
            conn.outbound.put_nowait(ErrorMessage.from_err(Err(ErrorCode.INVALID_MESSAGE, "表情不存在")))
            return None
        return wire_client.to_command(msg, origin=conn.nick, now=datetime.now(timezone.utc))
    if isinstance(msg, (wire_client.SetSmallBlind, wire_client.SetBuyIn, wire_client.SetBuyInLimits)):
        return _guard_room_config(conn, msg)  # 房配进 reduce 前按 gameconfig 上下限防护(见 changes/0043)
    if isinstance(msg, wire_client.DirectMessage):
        # 私信 shell 路由:防护 → 解析 uid → 落库 DMWrite → 在线投 DMDelivered,不进 GameLoop(见 changes/0038)。
        await route_direct_message(conn, msg, conns=conns, persist=persist, sessionmaker=sessionmaker)
        return None
    if isinstance(msg, wire_client.DMMarkRead):
        # 标记已读 shell 路由:解析 uid → put 已读游标 → 在线回执 DMRead,不进 GameLoop(见 changes/0039)。
        await route_dm_mark_read(conn, msg, conns=conns, persist=persist, sessionmaker=sessionmaker)
        return None
    # 身份盖 origin=会话 nick(不信报文);墙钟 now 由 shell 盖(core 不读钟,仅 StartHand 用,见 wire/client）。
    return wire_client.to_command(msg, origin=conn.nick, now=datetime.now(timezone.utc))


def _guard_room_config(
    conn: Connection, msg: "wire_client.SetSmallBlind | wire_client.SetBuyIn | wire_client.SetBuyInLimits"
) -> Command | None:
    # 房间参数配置进 reduce 前防护:按 gameconfig 上下限拒越界(core 不 import config,故 bounds 归 shell,
    # 见 changes/0043 / 0015)。越界回对应 Err + return None(不进 inbox);
    # 合法构 Command(身份盖连接 nick)。由 reduce 根据执行时的主持人和牌局状态判断权限与时机。
    if isinstance(msg, wire_client.SetSmallBlind):
        if not (gameconfig.MIN_SMALL_BLIND <= msg.amount <= gameconfig.MAX_SMALL_BLIND):
            conn.outbound.put_nowait(
                ErrorMessage.from_err(
                    Err(ErrorCode.INVALID_SMALL_BLIND, f"小盲额须在 [{gameconfig.MIN_SMALL_BLIND}, {gameconfig.MAX_SMALL_BLIND}]")
                )
            )
            return None
        return SetSmallBlind(origin=conn.nick, amount=msg.amount)
    if isinstance(msg, wire_client.SetBuyInLimits):
        # 买入限制(0128):正数、下限 ≤ 上限、不超过绝对上限;房间默认买入由 reduce 夹进新区间
        if not (1 <= msg.buy_in_min <= msg.buy_in_max <= BUY_IN_ABS_MAX):
            conn.outbound.put_nowait(
                ErrorMessage.from_err(
                    Err(ErrorCode.INVALID_BUY_IN, f"买入限制须满足 1 ≤ 下限 ≤ 上限 ≤ {BUY_IN_ABS_MAX}")
                )
            )
            return None
        return SetBuyInLimits(origin=conn.nick, buy_in_min=msg.buy_in_min, buy_in_max=msg.buy_in_max)
    # 默认买入:这里只挡离谱的数;是否在这桌的买入限制里由 reduce 按房间当前限制判(限制可改,0128)
    if not (1 <= msg.amount <= BUY_IN_ABS_MAX):
        conn.outbound.put_nowait(
            ErrorMessage.from_err(Err(ErrorCode.INVALID_BUY_IN, f"买入额须在 [1, {BUY_IN_ABS_MAX}]"))
        )
        return None
    return SetBuyIn(origin=conn.nick, amount=msg.amount)


BUY_IN_ABS_MAX = 1_000_000_000  # 买入限制的绝对上限(防溢出级别的离谱值)


ADMIN_MAX_GRANT = 1_000_000  # 单笔加码上限:防手滑多打几个 0(0115)


def _build_join(
    conn: Connection, msg: wire_client.JoinRoom, sessionmaker: async_sessionmaker[AsyncSession],
) -> LoadRoom:
    # 在 GameLoop 内按队列顺序读取余额，无需等待不相关的私信、补亮牌等普通写入。
    create = RoomCreate(
        small_blind=gameconfig.DEV_SMALL_BLIND,
        buy_in=gameconfig.DEV_BUY_IN,
        seats=gameconfig.DEV_SEATS,
        action_timeout=int(gameconfig.ACTION_TIMEOUT),  # 客户端画行动时钟用(0115)
        rit_timeout=int(gameconfig.RIT_DECISION_TIMEOUT),  # 发两次表态窗口(0115)
        next_hand_delay=int(gameconfig.config.NEXT_HAND_DELAY),  # 两手之间的倒计时(0117)
        buy_in_min=gameconfig.MIN_BUY_IN,  # 买入限制(0128)
        buy_in_max=gameconfig.MAX_BUY_IN,
    )
    return LoadRoom(conn.nick, msg.room, create, sessionmaker, account=conn.account, uid=conn.uid)


async def _displace(old: Connection) -> None:
    if old.blocked_put is not None:
        old.blocked_put.cancel()
    if old.sender_task is not None:
        old.sender_task.cancel()
    # 关旧 ws → 旧 Receiver 的 receive 报错退出(其 is_current=False,不投 Disconnect)。
    # **必须带上 4409**:不带码时客户端只看到一次普通关闭,与掉线无从分辨,于是照常退避重连——
    # 而它一重连就把刚上位的那条顶掉,对方再重连,两边无限互顶(0087 在浏览器里实测,6 秒 6 轮)。
    await _close_quietly(old.ws, code=WS_CLOSE_DISPLACED)


async def _close_quietly(ws: object, *, code: int) -> None:
    # 关 ws 并吞掉异常:已关 / 已断 / 对端消失都无害,关连接这一步绝不该反过来把调用方掀翻。
    try:
        await ws.close(code=code)  # type: ignore[attr-defined]
    except Exception:
        pass
