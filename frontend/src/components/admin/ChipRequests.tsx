"use client"

// 管理员的待批申请(0116):在别处收到钱以后,点「批准」才真正加上;没收到就「拒绝」。
// 浮在牌桌右上角,有申请才出现。只有管理员看得到;服务器还会按账号再验一次。

import { resolveChipRequest } from "@/store/actions"
import type { RoomState } from "@/store/room"
import { formatChips } from "@/utils/poker"

export default function ChipRequests({ state }: { state: RoomState }) {
  if (state.chipRequests.length === 0) return null
  const seated = new Set(state.seats.map((s) => s.nickname))
  const inHand = new Set(state.handStatus !== null ? state.players.map((p) => p.nickname) : [])
  return (
    <div
      data-testid="chip-requests"
      className="absolute right-3 top-3 z-40 w-[250px] rounded-2xl border border-emerald-400/50 bg-black/90 p-2.5 shadow-2xl backdrop-blur"
    >
      <p className="mb-1.5 flex items-center justify-between px-1 text-xs font-semibold text-emerald-200">
        加筹码申请
        <span className="rounded-full bg-emerald-500 px-1.5 text-[11px] font-bold text-black">{state.chipRequests.length}</span>
      </p>
      <ul className="flex flex-col gap-1.5">
        {state.chipRequests.map((r) => (
          <li key={r.id} data-chip-request={r.nickname} className="rounded-xl bg-white/5 p-2">
            <div className="flex items-baseline justify-between gap-2">
              <span className="truncate text-sm font-semibold text-white">{r.nickname}</span>
              <span className="num text-base font-bold text-emerald-300">+{formatChips(r.amount)}</span>
            </div>
            <p className="mb-1.5 text-[10px] text-slate-400">
              {!seated.has(r.nickname) ? "没坐下:加进账户" : inHand.has(r.nickname) ? "在这手里:打完再上桌" : "批准后直接上桌"}
            </p>
            <div className="grid grid-cols-2 gap-1.5">
              <button
                type="button"
                data-approve={r.id}
                onClick={() => resolveChipRequest(r.id, true)}
                className="h-8 rounded-lg bg-emerald-500 text-sm font-bold text-white hover:brightness-110"
              >
                批准
              </button>
              <button
                type="button"
                data-reject={r.id}
                onClick={() => resolveChipRequest(r.id, false)}
                className="h-8 rounded-lg border border-white/15 bg-white/5 text-sm font-semibold text-slate-200 hover:bg-red-500/20 hover:text-red-200"
              >
                拒绝
              </button>
            </div>
          </li>
        ))}
      </ul>
    </div>
  )
}
