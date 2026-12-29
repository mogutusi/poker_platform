"use client"

// 牌桌上方的播报:7-2 奖励。几秒后自己收起。

import { useEffect } from "react"
import { clearBounty, type RoomState } from "@/store/room"
import { formatChips } from "@/utils/poker"

export default function TableNotices({ state }: { state: RoomState }) {
  const { bounty } = state
  useEffect(() => {
    if (!bounty) return
    const t = setTimeout(clearBounty, 9000)
    return () => clearTimeout(t)
  }, [bounty])
  if (!bounty) return null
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
    </div>
  )
}
