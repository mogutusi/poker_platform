import random

from treys import Card as TreysCard
from treys import Evaluator

from app.core.cards import Card, CardRank, CardSuit

# 整副 52 张(花色 × 点数);洗牌从它复制,不原地改
FULL_DECK: list[Card] = [Card(rank, suit) for suit in CardSuit for rank in CardRank]

BOARD_CARDS = 5  # 一手最多的公共牌数:flop 3 + turn 1 + river 1(reduce 校验牌堆够发用)

_RNG = random.SystemRandom()  # 密码学随机;不变量 1 允许的本地非阻塞计算
_EVALUATOR = Evaluator()  # treys 单例;evaluate 是 O(1) 纯计算


def shuffled_deck() -> list[Card]:
    # 返回洗好的新牌堆;StartHand 不带 deck 时用它,带 deck(重放/测试)时不调
    deck = list(FULL_DECK)
    _RNG.shuffle(deck)
    return deck


def evaluate(board: list[Card], hole: tuple[Card, Card]) -> int:
    # treys 牌力分:**越小越强**;board 5 张 + hole 2 张(摊牌时补齐 board 再调)
    treys_board = [TreysCard.new(c.to_treys()) for c in board]
    treys_hole = [TreysCard.new(c.to_treys()) for c in hole]
    return _EVALUATOR.evaluate(treys_board, treys_hole)


# ── 摊牌时的「这手牌是什么」(0114,纯展示)──
# 胜负仍只由上面的 evaluate 判;这里只是把赢下(或输掉)的那手牌说清楚:用了哪 5 张、叫什么。

_RANK_ORDER = "23456789TJQKA"
_SINGULAR = {"2": "Two", "3": "Three", "4": "Four", "5": "Five", "6": "Six", "7": "Seven", "8": "Eight",
             "9": "Nine", "T": "Ten", "J": "Jack", "Q": "Queen", "K": "King", "A": "Ace"}
_PLURAL = {r: ("Sixes" if r == "6" else n + "s") for r, n in _SINGULAR.items()}


def _straight_high(values: list[int]) -> int | None:
    # values:5 张的点数下标(0=2 … 12=A),返回顺子的最高张下标;A-2-3-4-5 记 5 高;不是顺子返回 None
    v = sorted(set(values))
    if len(v) != 5:
        return None
    if v[4] - v[0] == 4:
        return v[4]
    if v == [0, 1, 2, 3, 12]:
        return 3  # wheel:Five high
    return None


def describe_five(five: tuple[Card, ...]) -> str:
    # 5 张牌的名称,英文,像牌室里说的那样:「Ten high straight」「Aces full of Jacks」
    ranks = [c.rank.value for c in five]
    values = [_RANK_ORDER.index(r) for r in ranks]
    flush = len({c.suit for c in five}) == 1
    high = _straight_high(values)
    counts: dict[str, int] = {}
    for r in ranks:
        counts[r] = counts.get(r, 0) + 1
    # 按(张数, 点数)降序:葫芦先三条后对子,两对先大对
    groups = sorted(counts.items(), key=lambda kv: (kv[1], _RANK_ORDER.index(kv[0])), reverse=True)
    top = max(ranks, key=_RANK_ORDER.index)
    if high is not None and flush:
        return "Royal flush" if high == 12 else f"{_SINGULAR[_RANK_ORDER[high]]} high straight flush"
    if groups[0][1] == 4:
        return f"Four of a kind, {_PLURAL[groups[0][0]]}"
    if groups[0][1] == 3 and groups[1][1] == 2:
        return f"{_PLURAL[groups[0][0]]} full of {_PLURAL[groups[1][0]]}"
    if flush:
        return f"{_SINGULAR[top]} high flush"
    if high is not None:
        return f"{_SINGULAR[_RANK_ORDER[high]]} high straight"
    if groups[0][1] == 3:
        return f"Three of a kind, {_PLURAL[groups[0][0]]}"
    if groups[0][1] == 2 and groups[1][1] == 2:
        return f"Two pair, {_PLURAL[groups[0][0]]} and {_PLURAL[groups[1][0]]}"
    if groups[0][1] == 2:
        return f"Pair of {_PLURAL[groups[0][0]]}"
    return f"{_SINGULAR[top]} high"


def best_hand(board: list[Card], hole: tuple[Card, Card]) -> tuple[tuple[Card, ...], str]:
    # 7 张里挑最强的 5 张(treys 分越小越强),返回(这 5 张, 名称)。同分取先遇到的那组。
    from itertools import combinations

    best: tuple[int, tuple[Card, ...]] | None = None
    for five in combinations([*hole, *board], 5):
        score = _EVALUATOR.evaluate([TreysCard.new(c.to_treys()) for c in five[:2]],
                                    [TreysCard.new(c.to_treys()) for c in five[2:]])
        if best is None or score < best[0]:
            best = (score, five)
    assert best is not None  # 摊牌时 board 已补齐 5 张,至少一组
    return best[1], describe_five(best[1])
