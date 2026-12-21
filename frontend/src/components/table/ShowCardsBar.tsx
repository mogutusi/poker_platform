"use client"

// 手牌结束后亮牌 / 盖牌(0116):不点就是盖牌;可以两张都亮,也可以只亮左边或右边那张。
// 摊牌时自动亮过的(赢家 / 全下)就不再出现。下一手开始就收起。

import { useState } from "react"
import PokerCard from "@/components/PokerCard"
import { showCards } from "@/store/actions"
import { toUiCards } from "@/utils/card"
import type { Card } from "@/types/wire.gen"

export default function ShowCardsBar({ hole, shown }: { hole: [Card, Card]; shown: [boolean, boolean] }) {
  const [mucked, setMucked] = useState(false)
  if (mucked || (shown[0] && shown[1])) return null
  const ui = toUiCards(hole)
  const one = (i: 0 | 1) =>
    !shown[i] && (
      <button
        type="button"
        data-show-card={i}
        onClick={() => showCards([i])}
        title={i === 0 ? "只亮左边这张" : "只亮右边这张"}
        className="flex h-10 items-center gap-1 rounded-lg border border-white/15 bg-white/5 pl-1 pr-2 text-xs text-slate-100 hover:border-amber-300/60"
      >
        <PokerCard card={ui[i]} size="sm" className="h-8 w-6 rounded" />
        亮这张
      </button>
    )
  return (
    <div data-testid="show-cards-bar" className="flex items-center gap-1.5 rounded-xl border border-amber-400/40 bg-black/70 p-1.5">
      <button
        type="button"
        data-show-card="both"
        onClick={() => showCards([0, 1])}
        className="h-10 rounded-lg bg-amber-400 px-3 font-condensed text-base font-bold text-black hover:brightness-110"
      >
        亮牌
      </button>
      {one(0)}
      {one(1)}
      <button
        type="button"
        data-show-card="muck"
        onClick={() => setMucked(true)}
        className="h-10 rounded-lg px-2 text-xs text-slate-400 hover:text-slate-200"
      >
        盖牌
      </button>
    </div>
  )
}
