"use client"

import { useMemo, type CSSProperties } from "react"
import PokerCard from "@/components/PokerCard"
import { cn } from "@/lib/utils"
import type { RoomState } from "@/store/room"
import { cardCode, toUiCards } from "@/utils/card"
import { formatChips } from "@/utils/poker"
import { ChipStack } from "./Chips"

interface Props {
  state: RoomState
  compact: boolean
  anyShown: boolean
  shownBoard: number
  shownSecond: boolean
  highlight: boolean
  best1?: ReadonlySet<string>
  best2?: ReadonlySet<string>
}

export default function CommunityBoard({
  state, compact, anyShown, shownBoard, shownSecond, highlight, best1, best2,
}: Props) {
  const playing = state.handStatus !== null
  const twice = state.secondBoard.length > 0
  const showSlots = playing || state.board.length > 0 || state.rabbit !== null
  const cards = useMemo(() => toUiCards(state.board), [state.board])
  const second = useMemo(() => toUiCards(state.secondBoard), [state.secondBoard])
  const rabbit = useMemo(() => (state.rabbit ? toUiCards(state.rabbit.cards) : []), [state.rabbit])
  // 两次发牌时，已经发过的公共牌只画一次。编号占用共用牌与分叉牌之间的独立一列。
  const split = state.secondBoard.findIndex((c, i) => !state.board[i] || cardCode(c) !== cardCode(state.board[i]))
  const face = compact || twice ? "sm" : "md"
  const recap = state.reveals.length ? "上一手摊牌" : state.rabbit
    ? `剩余公共牌 · ${state.rabbit.by} 看的` : anyShown ? "上一手亮牌" : "上一手"

  function cardStyle(winner: boolean) {
    return cn(
      "board-face h-full w-full hover:scale-100",
      highlight && (winner ? "ring-amber-300 ring-2" : "brightness-[0.82]"),
    )
  }

  return (
    <div className="community-area" data-twice={twice || undefined}>
      <div className="community-info">
        {(twice || state.ritTwice) && (
          <span data-testid="rit-twice-badge" className="rounded-full bg-amber-400 px-2 font-extrabold tracking-wide text-black shadow">
            RUN IT TWICE
          </span>
        )}
        {playing ? (
          <div className="board-pot flex items-center gap-1.5">
            {state.pot > 0 && !compact && <ChipStack amount={state.pot} label={false} maxCols={6} />}
            <span className="rounded-full bg-black/70 px-2 font-semibold text-amber-200 ring-1 ring-amber-500/40">
              Pot <span data-testid="pot-amount" className="num">{formatChips(state.pot)}</span>
            </span>
          </div>
        ) : (
          <span data-testid="showdown-recap" title={recap} className="truncate rounded-full bg-black/70 px-2 font-semibold text-emerald-200 ring-1 ring-emerald-500/40">
            {recap}
          </span>
        )}
      </div>

      {showSlots && (
        <div className="community-row" data-testid={twice ? "second-board" : undefined}>
          {[0, 1, 2, 3, 4].map(i => {
            const code = state.board[i] ? cardCode(state.board[i]) : ""
            const firstWins = best1?.has(code) ?? false
            if (split >= 0 && i >= split) {
              return (
                <div key={i} className="board-runs" data-split={i === split || undefined}>
                  <div data-board-slot data-run1-card>
                    {i === split && <span data-run-label="1">1</span>}
                    {cards[i] && i < shownBoard && (
                      <PokerCard card={cards[i]} size={face} className={cn("deal-in", cardStyle(firstWins))} />
                    )}
                  </div>
                  <div data-board-slot data-run2-card>
                    {i === split && <span data-run-label="2">2</span>}
                    {second[i] && shownSecond && (
                      <PokerCard card={second[i]} size={face} className={cn("deal-in", cardStyle(best2?.has(cardCode(state.secondBoard[i])) ?? false))} />
                    )}
                  </div>
                </div>
              )
            }
            const slide = i < 3 && !twice
            const remaining = rabbit[i - cards.length]
            return (
              <div key={i} data-board-slot style={{ zIndex: 5 - i }}>
                {cards[i] && i < shownBoard ? (
                  // 让外层负责位移，避免 WebKit 同时在动画层裁剪圆角并合成牌图。
                  <div
                    className={cn("h-full w-full", slide ? "flop-slide" : "deal-in")}
                    style={slide ? { "--dx": `calc(${-i} * (var(--card-w) + var(--board-gap)))` } as CSSProperties : undefined}
                  >
                    <PokerCard
                      card={cards[i]}
                      size={face}
                      fit="contain"
                      className={cardStyle(firstWins || (twice && !!best2?.has(code)))}
                    />
                  </div>
                ) : !playing && remaining ? (
                  <div data-rabbit-card className="deal-in h-full w-full opacity-60 outline-dashed outline-pink-300/80">
                    <PokerCard card={remaining} size={face} fit="contain" className="board-face h-full w-full hover:scale-100" />
                  </div>
                ) : null}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
