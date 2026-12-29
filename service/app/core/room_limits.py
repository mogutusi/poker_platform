"""新建牌桌共用的座位范围。观战者不占座，离线留座仍占用座位。"""

MIN_SEATS = 2
MAX_SEATS = 9


def validate_seat_count(count: int) -> None:
    if type(count) is not int or not MIN_SEATS <= count <= MAX_SEATS:
        raise ValueError(f"牌桌座位数必须为 {MIN_SEATS} 至 {MAX_SEATS}")
