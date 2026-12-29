"use client"

// 输光了(0125):手牌一结束就问——补筹码 / 观战 / 离开牌桌。倒计时在服务器:不选,时间到了自动起身观战
// (关了页面也一样)。选「补筹码」服务器多等 3 分钟:只可从已有账户余额买入。
// 筹码一补上、或者起身了,这个面板就自己收起。

import { useEffect, useState } from "react"
import RequestChips from "@/components/RequestChips"
import { cn } from "@/lib/utils"
import { bustChoice, buyIn } from "@/store/actions"
import type { RoomState } from "@/store/room"
import { formatChips } from "@/utils/poker"

export default function BustedPrompt({
  state,
  seat,
  onLeave,
}: {
  state: RoomState
  /** 我的座位号(0 起) */
  seat: number
  onLeave: () => void
}) {
  const prompt = state.bustPrompt
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 250)
    return () => clearInterval(t)
  }, [])
  if (!prompt) return null
  const left = Math.max(0, Math.ceil((prompt.deadline - now) / 1000))

  return (
    <div
      data-testid="busted-prompt"
      className="deal-in flex max-w-full flex-wrap items-center justify-center gap-x-3 gap-y-1 rounded-2xl border border-amber-400/50 bg-[#120d06]/95 p-2 text-center shadow-lg"
    >
      <div className="flex flex-wrap items-center justify-center gap-x-2">
        <p className="font-condensed text-base font-bold text-amber-200">筹码输光了</p>
        <p className="text-xs text-slate-300">
          <b data-busted-left={left} className={cn("num text-lg", left <= 10 ? "text-red-300" : "text-white")}>
            {left}
          </b>{" "}
          秒内不选，自动起身观战
        </p>
      </div>
      <RequestChips state={state} busted />
      {!prompt.adding ? (
        <div className="flex items-center gap-2">
          <button
            type="button"
            data-testid="busted-add"
            onClick={() => bustChoice("add")}
            className="h-10 rounded-xl bg-emerald-500 px-3 text-sm font-bold text-white hover:brightness-110"
          >
            补充筹码
          </button>
          <div className="grid grid-cols-2 gap-2 text-sm [&>button]:px-2">
            <button
              type="button"
              data-testid="busted-watch"
              onClick={() => bustChoice("watch")}
              className="h-10 rounded-xl border border-white/15 bg-white/5 font-semibold text-slate-100 hover:bg-white/10"
            >
              观战
            </button>
            <button
              type="button"
              data-testid="busted-leave"
              onClick={onLeave}
              className="h-10 rounded-xl border border-white/15 bg-white/5 font-semibold text-slate-100 hover:bg-red-500/20"
            >
              离开牌桌
            </button>
          </div>
        </div>
      ) : (
        <div className="flex flex-wrap items-center justify-center gap-2 [&>button]:px-2">
          <button
            type="button"
            data-testid="busted-buyin"
            disabled={state.buyInPending || state.connection !== "open"}
            onClick={() => buyIn(seat, state.buyIn)}
            className="h-11 rounded-xl bg-emerald-500 font-condensed text-lg font-bold text-white hover:brightness-110"
          >
            从账户买入 {formatChips(state.buyIn)}
          </button>
          <button
            type="button"
            data-testid="busted-leave"
            onClick={onLeave}
            className="h-10 rounded-xl border border-white/15 bg-white/5 text-sm text-slate-100 hover:bg-white/10"
          >
            离开牌桌
          </button>
          <button
            type="button"
            onClick={() => bustChoice("watch")}
            className="h-9 rounded-xl text-sm text-slate-400 hover:text-slate-200"
          >
            算了，观战
          </button>
        </div>
      )}
    </div>
  )
}
