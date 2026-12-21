"use client"

// 牌桌上方的播报:7-2 奖励、管理员加筹码。几秒后自己收起。

import { useEffect } from "react"
import { clearBounty, clearRequestResult, dismissChipNotice, type RoomState } from "@/store/room"
import { formatChips } from "@/utils/poker"

const WHERE: Record<string, string> = { seat: "已上桌", after_hand: "这手结束后上桌", account: "已加进账户" }

export default function TableNotices({ state }: { state: RoomState }) {
  const { bounty, chipNotices, myRequestResult } = state
  useEffect(() => {
    if (!myRequestResult) return
    const t = setTimeout(clearRequestResult, 6000)
    return () => clearTimeout(t)
  }, [myRequestResult])
  useEffect(() => {
    if (!bounty) return
    const t = setTimeout(clearBounty, 9000)
    return () => clearTimeout(t)
  }, [bounty])
  useEffect(() => {
    const timers = chipNotices.map((n) => setTimeout(() => dismissChipNotice(n.at), 6000))
    return () => timers.forEach(clearTimeout)
  }, [chipNotices])

  if (!bounty && chipNotices.length === 0 && !myRequestResult) return null
  return (
    <div className="pointer-events-none absolute left-1/2 top-3 z-40 flex -translate-x-1/2 flex-col items-center gap-1.5">
      {bounty && (
        <div
          data-testid="seven-deuce-bounty"
          className="deal-in rounded-xl border border-fuchsia-400/60 bg-gradient-to-b from-fuchsia-700/90 to-purple-900/90 px-4 py-2 text-center shadow-xl"
        >
          <p className="font-condensed text-lg font-bold tracking-wide text-white">🎯 7-2 奖励!</p>
          <p className="text-xs text-fuchsia-100">
            <b>{bounty.nickname}</b> 拿 7-2 赢下这手,每人付 {formatChips(bounty.per_player)},共{" "}
            <b className="num">{formatChips(bounty.total)}</b>
          </p>
        </div>
      )}
      {myRequestResult && (
        <div
          data-testid="my-request-result"
          className={
            myRequestResult.outcome === "approved"
              ? "deal-in rounded-full border border-emerald-400/60 bg-emerald-700/90 px-3 py-1 text-xs font-semibold text-white shadow-lg"
              : "deal-in rounded-full border border-red-400/60 bg-red-900/90 px-3 py-1 text-xs font-semibold text-red-100 shadow-lg"
          }
        >
          你申请的 +{formatChips(myRequestResult.amount)} {myRequestResult.outcome === "approved" ? "已批准" : "被拒绝了"}
        </div>
      )}
      {chipNotices.map((n) => (
        <div
          key={n.at}
          data-testid="chips-added"
          className="deal-in rounded-full border border-emerald-400/50 bg-black/80 px-3 py-1 text-xs text-emerald-100 shadow-lg"
        >
          <b>{n.nickname}</b> +<span className="num font-bold">{formatChips(n.amount)}</span> 筹码 · {WHERE[n.applied]}
        </div>
      ))}
    </div>
  )
}
