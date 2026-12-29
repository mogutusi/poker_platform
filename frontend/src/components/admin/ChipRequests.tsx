"use client"

// 管理员的待批申请(0116):在别处收到钱以后,点「批准」才真正加上;没收到就「拒绝」。
// 牌桌上浮在右上角,大厅里放在侧栏;有申请才出现。只有管理员看得到;服务器还会按账号再验一次。

import { useState } from "react"
import { resolveChipRequest } from "@/store/actions"
import type { RoomState } from "@/store/room"
import { formatChips } from "@/utils/poker"

export default function ChipRequests({ state, floating = true }: { state: RoomState; floating?: boolean }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const resolve = async (id: number, approve: boolean) => {
    setBusy(true)
    setError("")
    try {
      await resolveChipRequest(id, approve)
    } catch {
      setError("请确认申请人已离房，再核对账户上限、提现和申请状态。")
    } finally {
      setBusy(false)
    }
  }
  // 管理员也可以审批自己的申请。
  if (state.chipRequests.length === 0) return null
  return (
    <div
      data-testid="chip-requests"
      className={
        floating
          ? "absolute right-3 top-3 z-40 w-[250px] rounded-2xl border border-emerald-400/50 bg-black/90 p-2.5 shadow-2xl backdrop-blur"
          : "w-full rounded-2xl border border-emerald-400/50 bg-black/70 p-2.5 shadow-xl"
      }
    >
      <p className="mb-1.5 flex items-center justify-between px-1 text-xs font-semibold text-emerald-200">
        加筹码申请
        <span className="rounded-full bg-emerald-500 px-1.5 text-[11px] font-bold text-black">{state.chipRequests.length}</span>
      </p>
      {error && <p role="alert" className="mb-2 text-xs text-amber-200">{error}</p>}
      <ul className="flex flex-col gap-1.5">
        {state.chipRequests.map((r) => (
          <li key={r.id} data-chip-request={r.nickname} className="rounded-xl bg-white/5 p-2">
            <div className="flex items-baseline justify-between gap-2">
              <span className="truncate text-sm font-semibold text-white">{r.nickname}{r.uid != null && ` · UID ${r.uid}`}</span>
              <span className="num text-base font-bold text-emerald-300">+{formatChips(r.amount)}</span>
            </div>
            <p className="mb-1.5 text-[10px] text-slate-400">
              申请人须在大厅，批准后只入账户。
            </p>
            <div className="grid grid-cols-2 gap-1.5">
              <button
                type="button"
                data-approve={r.id}
                disabled={busy}
                onClick={() => void resolve(r.id, true)}
                className="h-8 rounded-lg bg-emerald-500 text-sm font-bold text-white hover:brightness-110"
              >
                批准
              </button>
              <button
                type="button"
                data-reject={r.id}
                disabled={busy}
                onClick={() => void resolve(r.id, false)}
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
