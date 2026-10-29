"""摊牌时的「这手牌是什么」(0114):最强 5 张 + 英文名称。胜负另由 evaluate 判,这里只验展示。"""

import pytest

from app.core.deck import best_hand, describe_five
from tests.builders import card


def cards(s: str):
    return tuple(card(x) for x in s.split())


@pytest.mark.parametrize(
    "five, name",
    [
        ("Ah Kh Qh Jh Th", "Royal flush"),
        ("9c 8c 7c 6c 5c", "Nine high straight flush"),
        ("9s 9h 9d 9c 2s", "Four of a kind, Nines"),
        ("As Ah Ad Js Jc", "Aces full of Jacks"),
        ("6s 6h 6d Ks Kc", "Sixes full of Kings"),
        ("Ad Jd 8d 4d 2d", "Ace high flush"),
        ("Ts 9h 8d 7c 6s", "Ten high straight"),
        ("5s 4h 3d 2c As", "Five high straight"),
        ("7s 7h 7d Kc 2s", "Three of a kind, Sevens"),
        ("Ks Kh 4d 4c 9s", "Two pair, Kings and Fours"),
        ("Qs Qh 9d 4c 2s", "Pair of Queens"),
        ("As Jh 9d 4c 2s", "Ace high"),
    ],
)
def test_names(five, name):
    assert describe_five(cards(five)) == name


def test_best_five_uses_the_right_cards():
    board = list(cards("Th 9s 8d 2c Kh"))
    five, name = best_hand(board, cards("Jc 7h"))  # J-T-9-8-7 顺子:K 和 2 不在里面
    assert name == "Jack high straight"
    assert {c.to_treys() for c in five} == {"Jc", "Th", "9s", "8d", "7h"}


def test_board_plays():
    board = list(cards("As Ks Qs Js Ts"))
    five, name = best_hand(board, cards("2c 3d"))  # 公共牌就是皇家同花顺,底牌不用
    assert name == "Royal flush" and {c.to_treys() for c in five} == {"As", "Ks", "Qs", "Js", "Ts"}
