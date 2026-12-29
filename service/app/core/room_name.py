"""入站报文和房间配置共用的约束。为牌谱唯一键预留手号和开局时间。"""


def validate_room_name(value: str) -> str:
    if not 1 <= len(value) <= 64 or value != value.strip() or "\x00" in value:
        raise ValueError("room must be 1-64 characters without surrounding spaces or NUL")
    return value
