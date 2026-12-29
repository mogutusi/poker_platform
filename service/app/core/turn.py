"""客户端只原样回传标识。校验既用于入队前筛选，也必须在单写者提交前重做。"""

from app.core.commands import PlayerAction
from app.core.domain import Hand, Room
from app.core.errors import Err, ErrorCode


def hand_key(room: str, hand: Hand) -> str:
    # 房间销毁重建后 seq 可能从头计数。用与手牌历史相同的开局时间区分。
    return f"{room}:{hand.seq}@{hand.start_time:%Y%m%dT%H%M%S%f}"


def turn_id(room: str, hand: Hand) -> str | None:
    return None if hand.acting_position is None else f"{hand_key(room, hand)}/{hand.epoch}"


def check_turn(room_name: str | None, room: Room | None, cmd: PlayerAction) -> Err | None:
    if room_name is None or room is None:
        return Err(ErrorCode.NOT_IN_ROOM, "PlayerAction:发起人不在任何房间")
    hand = room.hand
    if hand is None:
        return Err(ErrorCode.NO_HAND, "无进行中手牌")
    if cmd.turn_id != turn_id(room_name, hand):
        return Err(ErrorCode.STALE_TURN, "回合已结束")
    pos = hand.acting_position
    if pos is None or hand.players[pos].nickname != cmd.origin:
        return Err(ErrorCode.NOT_YOUR_TURN, f"非 {cmd.origin} 的行动回合")
    return None
