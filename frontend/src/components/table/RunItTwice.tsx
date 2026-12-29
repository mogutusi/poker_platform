"use client"

// 全下后「发两次吗?」:服务器问在局的人,全员同意才发两次;有人不同意或到时没表态,就只发一次。
// 这里只显示问题、谁已经同意、倒计时,以及给被问到的人两颗按钮——结果由服务器宣布。

import { useEffect, useState } from "react"
import { cn } from "@/lib/utils"
import { voteRunItTwice } from "@/store/actions"
import type { RoomState } from "@/store/room"

export default function RunItTwice({ rit, me }: { rit: NonNullable<RoomState["rit"]>; me: string | null }) {
  const [now, setNow] = useState(() => Date.now())
  const [voted, setVoted] = useState<boolean | null>(null)
  useEffect(() => {
    setVoted(null) // 新的一次问
  }, [rit.startedAt])
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 250)
    return () => clearInterval(t)
  }, [])
  const left = Math.max(0, Math.ceil(rit.timeoutS - (now - rit.startedAt) / 1000))
  const asked = me !== null && rit.players.includes(me)
  const iAgreed = me !== null && rit.agreed.includes(me)
  const vote = (agree: boolean) => {
    setVoted(agree)
    voteRunItTwice(agree)
  }
  return (
    <div
      data-testid="rit-prompt"
      className="deal-in flex max-w-full flex-wrap items-center justify-center gap-x-4 gap-y-1 rounded-2xl border border-amber-400/50 bg-black/85 p-2 text-center shadow-lg backdrop-blur"
    >
      <div className="flex items-center gap-2">
        <p className="font-condensed text-lg font-bold tracking-wide text-amber-200">ALL-IN · 发两次?</p>
        <span className={cn("num rounded-md px-1.5 text-sm font-bold", left <= 4 ? "bg-red-500/25 text-red-200" : "bg-white/10 text-slate-100")}>
          {left}s
        </span>
      </div>
      <div className="flex max-w-lg flex-wrap justify-center gap-1.5">
        {rit.players.map((n) => (
          <span
            key={n}
            className={cn(
              "rounded-full px-2 py-0.5 text-xs font-semibold",
              rit.agreed.includes(n) ? "bg-emerald-500/25 text-emerald-200 ring-1 ring-emerald-400/50" : "bg-white/10 text-slate-300",
            )}
          >
            {rit.agreed.includes(n) ? "✓ " : "… "}
            {n}
          </span>
        ))}
      </div>
      {asked && !iAgreed && voted === null ? (
        <div className="grid grid-cols-2 gap-2 [&>button]:min-w-24">
          <button
            type="button"
            data-testid="rit-yes"
            onClick={() => vote(true)}
            className="h-10 rounded-xl bg-emerald-500 font-condensed text-lg font-bold text-white hover:brightness-110"
          >
            发两次
          </button>
          <button
            type="button"
            data-testid="rit-no"
            onClick={() => vote(false)}
            className="h-10 rounded-xl border border-white/20 bg-white/5 font-condensed text-lg font-semibold text-slate-100 hover:bg-white/10"
          >
            只发一次
          </button>
        </div>
      ) : (
        <p className="mt-2 text-xs text-slate-400">
          {asked ? (iAgreed || voted ? "你已同意,等其他人…" : "你选了只发一次") : "等全下的玩家决定…"} 全员同意才发两次
        </p>
      )}
    </div>
  )
}
