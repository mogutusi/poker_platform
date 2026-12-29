"use client"

// 两手之间的倒计时(0117,服务器管):默认 15 秒后自动开下一手;所有该打的人都点「下一手」就立刻开;
// 谁都可以点「+10 秒」多等一会儿(看亮牌、聊两句、等批筹码)。

import { useEffect, useState } from "react"
import { cn } from "@/lib/utils"
import { extendNextHand, voteNextHand } from "@/store/actions"
import type { RoomState } from "@/store/room"

export default function NextHandBar({ nextHand, me }: { nextHand: NonNullable<RoomState["nextHand"]>; me: string | null }) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 250)
    return () => clearInterval(t)
  }, [])
  const left = Math.max(0, Math.ceil((nextHand.deadline - now) / 1000))
  const canVote = me !== null && nextHand.eligible.includes(me)
  const voted = me !== null && nextHand.votes.includes(me)
  return (
    <div data-testid="next-hand-bar" className="flex max-w-full flex-wrap items-center justify-center gap-1 rounded-xl border border-amber-500/40 bg-black/60 p-1 sm:gap-2 sm:p-1.5 sm:pl-3">
      <span className="whitespace-nowrap text-xs text-amber-100 sm:text-sm">
        下一手 <b data-next-hand-left={left} className="num text-lg text-amber-300">{left}</b> 秒
      </span>
      {canVote && (
        <button
          type="button"
          data-testid="next-hand-vote"
          disabled={voted}
          onClick={voteNextHand}
          className={cn(
            "h-10 whitespace-nowrap rounded-lg px-2 font-condensed text-sm font-semibold sm:px-4 sm:text-lg",
            voted ? "bg-emerald-500/20 text-emerald-200" : "bg-gold text-[#1a1405] hover:brightness-110",
          )}
        >
          {voted ? "✓ 等其他人" : "下一手"}
          <span className="num ml-1.5 text-sm opacity-70">
            {nextHand.votes.length}/{nextHand.eligible.length}
          </span>
        </button>
      )}
      <button
        type="button"
        data-testid="next-hand-extend"
        onClick={extendNextHand}
        className="h-10 whitespace-nowrap rounded-lg border border-white/15 bg-white/5 px-2 text-sm font-semibold text-slate-100 hover:bg-white/10 sm:px-3"
      >
        +10 秒
      </button>
    </div>
  )
}
