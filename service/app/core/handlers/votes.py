"""新玩家免盲投票的资格、快照和表决。"""

from app.core.commands import OpenFreeEntryVote, VoteFreeEntry
from app.core.domain import EntryVote, Room, Work
from app.core.enums import UserStatus
from app.core.errors import Err, ErrorCode
from app.core.events import Broadcast, Event
from app.core.handlers.shared import ReduceResult
from app.wire.server import FreeEntryVoteClosed, FreeEntryVoteUpdated, FreeEntryVoteView


# ── 免盲投票(OpenFreeEntryVote / VoteFreeEntry)── rules.md ①「免盲投票」+ 测试 ①.12-15
def open_free_entry_vote(work: Work, cmd: OpenFreeEntryVote) -> ReduceResult:
    # 为当前 new_here 玩家开一次免盲投票。门槛:在房 + 有候选 + 有合格投票人(后者兼挡真空通过,见决策 3/5);
    # 已有进行中投票则幂等 no-op(不重置已有 approvals,防反复开票刷票)。
    room = work.room
    nick = cmd.origin
    if room is None or nick is None or nick not in room.users_in_room:
        return [], Err(ErrorCode.NOT_IN_ROOM, f"{nick} 不在任何房间,无法开免盲投票")
    if room.entry_vote is not None:
        return [], None  # 已有投票进行中 → 幂等忽略,保留现有 approvals
    candidates = _free_entry_candidates(room)
    voters = _voters(room)
    if not candidates or not voters:
        return [], Err(
            ErrorCode.CANNOT_OPEN_VOTE, f"无可免盲候选或无合格投票人(candidates={len(candidates)} voters={len(voters)})"
        )
    # 冻结候选:approver 的同意只针对开票这批 new_here。后来就座者不在 vote.candidates → 不蹭车;
    # 原候选离场 → 票失对象(见 _finish_entry_vote)。否则旧 approvals 会被复用去免一个无人投过的新候选(防躲盲)。
    room.entry_vote = EntryVote(candidates=frozenset(candidates))
    msg = FreeEntryVoteUpdated(candidates=tuple(sorted(candidates)), voters=tuple(sorted(voters)), approvals=())
    return [Broadcast(room=work.room_name, msg=msg)], None


def vote_free_entry(work: Work, cmd: VoteFreeEntry) -> ReduceResult:
    # 合格投票人表态:reject 即失败清空;approve 累加后若全票(非空)则通过快照,否则广播进度。
    room = work.room
    nick = cmd.origin
    if room is None or nick is None or nick not in room.users_in_room:
        return [], Err(ErrorCode.NOT_IN_ROOM, f"{nick} 不在任何房间")
    vote = room.entry_vote
    if vote is None:
        return [], Err(ErrorCode.NO_VOTE_IN_PROGRESS, f"{nick} 投票但当前无进行中免盲投票")
    if nick not in _voters(room):
        return [], Err(ErrorCode.NOT_A_VOTER, f"{nick} 非合格投票人(须已入局且 READY_TO_PLAY)")
    if cmd.approve:
        vote.approvals.add(nick)
    else:
        vote.rejected = True  # 一票否决(rules.md ①「免盲投票」)
    closed = _finish_entry_vote(work, room)
    if closed is not None:
        return closed, None
    # 未终结 → 广播当前进度(候选取「开票冻结集 ∩ 仍在的 new_here」;赞成只算仍合格投票人,剔除已离场的陈旧 approval)
    projection = _entry_vote_projection(room)
    assert projection is not None  # 未终结 ⇒ entry_vote 还在
    candidates_now, voters_now, approvals_now = projection
    msg = FreeEntryVoteUpdated(candidates=candidates_now, voters=voters_now, approvals=approvals_now)
    return [Broadcast(room=work.room_name, msg=msg)], None


def _voters(room: Room) -> set[str]:
    # 合格投票人(rules.md ①「免盲投票」):已入局(非 new_here)且 READY_TO_PLAY 的座位——其 EV 受「放人免费进来」影响。
    return {
        s.nickname
        for s in room.seats
        if s is not None
        and not s.new_here
        and room.users_in_room.get(s.nickname) is UserStatus.READY_TO_PLAY
    }


def _free_entry_candidates(room: Room) -> set[str]:
    # 受这次入局盲影响的新玩家 = 当前 new_here 座位;通过时快照进 waive_entry_for(rules.md ① / ①.14 防蹭车)。
    return {s.nickname for s in room.seats if s is not None and s.new_here}


def entry_vote_view(room: Room) -> FreeEntryVoteView | None:
    # 同一份投影包成 StateSnapshot 的嵌套值对象(BUG-9:重连/顶替只发快照,不重发投票事件)。
    projection = _entry_vote_projection(room)
    if projection is None:
        return None
    candidates_now, voters_now, approvals_now = projection
    return FreeEntryVoteView(candidates=candidates_now, voters=voters_now, approvals=approvals_now)


def _entry_vote_projection(room: Room) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]] | None:
    # 进行中免盲投票的公开态 (candidates, voters, approvals);无投票为 None。
    # 三处共用(开票广播 / 进度广播 / StateSnapshot 投影),所以候选与赞成的口径不会各说各话:
    # 候选 = 开票冻结集 ∩ 仍在的 new_here(后来者不蹭车、离场者失对象);投票人**每次实时重算**
    # (rules.md ①),赞成只算仍合格的那些。快照因此必须现算,不能存一份(见 changes/0088)。
    vote = room.entry_vote
    if vote is None:
        return None
    voters = _voters(room)
    return (
        tuple(sorted(vote.candidates & _free_entry_candidates(room))),
        tuple(sorted(voters)),
        tuple(sorted(vote.approvals & voters)),
    )


def _finish_entry_vote(work: Work, room: Room) -> list[Event] | None:
    # 投票终结判定:rejected → 失败;候选全离场(冻结集已无在场 new_here)→ 票失对象、失败;
    # voters 非空且全 approve → 通过(免掉仍在的原候选)。三者皆清空 entry_vote;未终结返 None(供静默重算)。
    vote = room.entry_vote
    assert vote is not None
    if vote.rejected:
        room.entry_vote = None
        return [Broadcast(room=work.room_name, msg=FreeEntryVoteClosed(passed=False, waived=()))]
    waived = vote.candidates & _free_entry_candidates(room)  # 冻结候选 ∩ 仍在的 new_here(离场者剔除、后来者不入)
    if not waived:
        # 原候选全离场 / 已被 StartHand 消费 → 投票失去对象,失败清空(与开票门槛对称,不产无意义 passed=True)
        room.entry_vote = None
        return [Broadcast(room=work.room_name, msg=FreeEntryVoteClosed(passed=False, waived=()))]
    voters = _voters(room)
    # 真空守门(决策 3):voters 非空才可能通过——否则 ∅⊆approvals 会瞬间「全票」误免;bootstrap 本就免费、无需投票。
    if voters and voters <= vote.approvals:
        room.waive_entry_for |= waived  # 免掉仍在的原候选(union,不覆盖既有快照);start_hand 消费并清空
        room.entry_vote = None
        return [Broadcast(room=work.room_name, msg=FreeEntryVoteClosed(passed=True, waived=tuple(sorted(waived))))]
    return None


def maybe_resolve_entry_vote(work: Work, room: Room) -> list[Event]:
    # 投票人集合变了(离场/坐出/起身/准备)之后重算(rules.md ①.15):
    #   - 因此达成全票 → 通过,产 Closed;
    #   - 否则票还在 → **补一条 FreeEntryVoteUpdated**,把新的公开态告诉全房(0088)。
    # 后半条是 BUG-9 的另一半:客户端的 voters 是收到事件时的那一份,不补发就会永久过期——
    # 最要命的一例是「重连回来的人再点 Ready」:他这才成为合格投票人,而没有任何事件说过这件事,
    # 于是他的面板一直显示「你不是本次的投票人」,全票制下这张票就此卡死。
    if room.entry_vote is None:
        return []
    closed = _finish_entry_vote(work, room)
    if closed is not None:
        return closed
    projection = _entry_vote_projection(room)
    assert projection is not None  # 未终结 ⇒ entry_vote 还在
    candidates_now, voters_now, approvals_now = projection
    return [
        Broadcast(
            room=work.room_name,
            msg=FreeEntryVoteUpdated(
                candidates=candidates_now, voters=voters_now, approvals=approvals_now
            ),
        )
    ]
