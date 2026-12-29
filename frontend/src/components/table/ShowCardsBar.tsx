"use client"

// 亮牌(0116 / 0117 / 0119)。两种用法:
//   手牌结束后:亮牌(两张)/ 亮其中一张 / 盖牌(不点就是盖牌)。亮了不收回。起身 / 暂离后不再出现。
//   手牌进行中(midHand):只有单挑时能亮**一张**给对面看,亮着的那张可以点「收回」;收回后只能再亮同一张,另一张一直灰。
//     不是单挑时按钮在,但是灰的;亮了一张,另一张也是灰的。

import { useState } from "react"
import { cn } from "@/lib/utils"
import { showCards } from "@/store/actions"
import type { Card } from "@/types/wire.gen"

const SUIT: Record<string, string> = { s: "♠", h: "♥", d: "♦", c: "♣" }
const label = (c: Card) => `${c.rank === "T" ? "10" : c.rank}${SUIT[c.suit] ?? c.suit}`
const red = (c: Card) => c.suit === "h" || c.suit === "d"

export default function ShowCardsBar({
  hole,
  shown,
  midHand = false,
  enabled = true,
  lock = null,
}: {
  /** midHand 时:这手已经亮过哪一张(收回后也只能再亮它,另一张一直灰) */
  lock?: 0 | 1 | null
  hole: [Card, Card]
  shown: [boolean, boolean]
  /** 手牌进行中(单挑)亮一张 */
  midHand?: boolean
  /** midHand 时:现在是不是单挑(不是就全灰) */
  enabled?: boolean
}) {
  const [mucked, setMucked] = useState(false)
  const cardText = (i: 0 | 1) => <b className={red(hole[i]) ? "text-red-400" : "text-white"}>{label(hole[i])}</b>
  const btn =
    "h-10 shrink-0 whitespace-nowrap rounded-lg border px-2 text-sm transition-colors disabled:cursor-not-allowed disabled:border-white/5 disabled:bg-white/[0.02] disabled:text-slate-500 disabled:opacity-60 sm:px-2.5"

  if (midHand) {
    const showing: 0 | 1 | null = shown[0] ? 0 : shown[1] ? 1 : null
    return (
      <div
        data-testid="show-cards-midhand"
        title={
          enabled ? "单挑中:可以亮一张给对面看,再点收回(收回后只能再亮同一张)" : "只有单挑(只剩两个人)时才能亮牌"
        }
        className="flex max-w-full items-center gap-1 rounded-xl border border-amber-400/30 bg-black/70 p-0.5 lg:gap-1.5 lg:p-1.5"
      >
        {([0, 1] as const).map((i) =>
          showing === i ? (
            <button
              key={i}
              type="button"
              data-show-card={i}
              data-showing
              onClick={() => showCards([])}
              className={cn(btn, "border-amber-300/70 bg-amber-400/20 text-amber-100 hover:bg-amber-400/30")}
            >
              收回 {cardText(i)}
            </button>
          ) : (
            <button
              key={i}
              type="button"
              data-show-card={i}
              disabled={!enabled || showing !== null || (lock !== null && lock !== i)}
              onClick={() => showCards([i])}
              className={cn(btn, "border-white/15 bg-white/5 text-slate-100 enabled:hover:border-amber-300/60")}
            >
              亮 {cardText(i)}
            </button>
          ),
        )}
      </div>
    )
  }

  if (mucked || (shown[0] && shown[1])) return null
  const one = (i: 0 | 1) =>
    !shown[i] && (
      <button
        type="button"
        data-show-card={i}
        onClick={() => showCards([i])}
        title={i === 0 ? "只亮左边这张" : "只亮右边这张"}
        className={cn(btn, "border-white/15 bg-white/5 text-slate-100 hover:border-amber-300/60")}
      >
        亮 {cardText(i)}
      </button>
    )
  return (
    <div
      data-testid="show-cards-bar"
      className="flex max-w-full flex-wrap items-center justify-center gap-1 rounded-xl border border-amber-400/40 bg-black/70 p-1 sm:gap-1.5 sm:p-1.5"
    >
      <button
        type="button"
        data-show-card="both"
        onClick={() => showCards([0, 1])}
        className="h-10 shrink-0 whitespace-nowrap rounded-lg bg-amber-400 px-2 font-condensed text-base font-bold text-black hover:brightness-110 sm:px-3"
      >
        亮牌
      </button>
      {one(0)}
      {one(1)}
      <button
        type="button"
        data-show-card="muck"
        onClick={() => setMucked(true)}
        className="h-10 whitespace-nowrap rounded-lg px-2 text-xs text-slate-400 hover:text-slate-200"
      >
        盖牌
      </button>
    </div>
  )
}
