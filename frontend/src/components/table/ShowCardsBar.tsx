"use client"

// 手牌结束后亮牌 / 盖牌(0116):不点就是盖牌;可以两张都亮,也可以只亮左边或右边那张。
// 摊牌时自动亮过的(赢家 / 全下)就不再出现。下一手开始就收起。
// 手牌进行中只剩两个人(单挑)时也能亮(0117),亮了就一直亮着。

import { useState } from "react"
import { showCards } from "@/store/actions"
import type { Card } from "@/types/wire.gen"

export default function ShowCardsBar({
  hole,
  shown,
  midHand = false,
}: {
  hole: [Card, Card]
  shown: [boolean, boolean]
  /** 手牌进行中(单挑)亮牌:不给「盖牌」(本来就扣着),提示一句 */
  midHand?: boolean
}) {
  const [mucked, setMucked] = useState(false)
  if (mucked || (shown[0] && shown[1])) return null
  // 用文字标出是哪张(「亮 A♠」),不画牌面图:这里不是桌面,画图会和桌上的牌混在一起
  const SUIT: Record<string, string> = { s: "♠", h: "♥", d: "♦", c: "♣" }
  const label = (c: Card) => `${c.rank === "T" ? "10" : c.rank}${SUIT[c.suit] ?? c.suit}`
  const red = (c: Card) => c.suit === "h" || c.suit === "d"
  const one = (i: 0 | 1) =>
    !shown[i] && (
      <button
        type="button"
        data-show-card={i}
        onClick={() => showCards([i])}
        title={i === 0 ? "只亮左边这张" : "只亮右边这张"}
        className="h-10 shrink-0 whitespace-nowrap rounded-lg border border-white/15 bg-white/5 px-2.5 text-sm text-slate-100 hover:border-amber-300/60"
      >
        亮 <b className={red(hole[i]) ? "text-red-400" : "text-white"}>{label(hole[i])}</b>
      </button>
    )
  return (
    <div
      data-testid={midHand ? "show-cards-midhand" : "show-cards-bar"}
      title={midHand ? "单挑中:可以亮一张或两张给对面看" : undefined}
      className="flex shrink-0 flex-nowrap items-center gap-1.5 rounded-xl border border-amber-400/40 bg-black/70 p-1.5"
    >
      <button
        type="button"
        data-show-card="both"
        onClick={() => showCards([0, 1])}
        className="h-10 shrink-0 whitespace-nowrap rounded-lg bg-amber-400 px-3 font-condensed text-base font-bold text-black hover:brightness-110"
      >
        亮牌
      </button>
      {one(0)}
      {one(1)}
      {!midHand && (
      <button
        type="button"
        data-show-card="muck"
        onClick={() => setMucked(true)}
        className="h-10 rounded-lg px-2 text-xs text-slate-400 hover:text-slate-200"
      >
        盖牌
      </button>
      )}
    </div>
  )
}
