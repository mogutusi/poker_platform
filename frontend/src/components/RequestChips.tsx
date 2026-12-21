"use client"

// 申请加筹码(0116):在别处付了钱,在这里开一张申请,管理员收到钱后批准才加上。
// 一人同时一张;等待期间可以撤回。坐着的人批准后直接上桌(在手里就打完这手再上),没坐下的进账户。

import { useEffect, useRef, useState } from "react"
import { cn } from "@/lib/utils"
import { cancelChipRequest, requestChips } from "@/store/actions"
import type { RoomState } from "@/store/room"
import { formatChips } from "@/utils/poker"

export default function RequestChips({
  state,
  prominent = false,
  buyIn,
}: {
  state: RoomState
  prominent?: boolean
  /** 快捷额度按这个买入额的 1 / 2 / 5 倍;牌桌上取房间的,大厅里传进来 */
  buyIn?: number
}) {
  const [open, setOpen] = useState(false)
  const [custom, setCustom] = useState("")
  const [err, setErr] = useState<string | null>(null)
  const box = useRef<HTMLDivElement>(null)
  const mine = state.chipRequests.find((r) => r.nickname === state.me)

  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener("mousedown", close)
    return () => document.removeEventListener("mousedown", close)
  }, [open])
  useEffect(() => {
    if (mine) setOpen(false)
  }, [mine])

  if (!state.me) return null

  if (mine) {
    return (
      <div
        data-testid="my-chip-request"
        className="flex items-center gap-2 rounded-lg border border-amber-400/50 bg-amber-500/10 px-2.5 py-1.5 text-xs text-amber-100"
      >
        <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-amber-300" />
        申请 <b className="num">+{formatChips(mine.amount)}</b> 等待批准
        <button type="button" onClick={() => void cancelChipRequest().catch(() => undefined)} className="ml-1 rounded px-1.5 text-amber-300 underline-offset-2 hover:underline">
          撤回
        </button>
      </div>
    )
  }

  const base = buyIn ?? (state.buyIn || 100)
  const presets = [base, base * 2, base * 5]
  const n = Math.floor(Number(custom))
  const send = (amount: number) => {
    setErr(null)
    requestChips(amount)
      .then(() => setCustom(""))
      .catch((e: { status?: number }) => setErr(e?.status === 409 ? "已经有一张待批的申请了" : "申请没发出去,再试一次"))
  }
  return (
    <div ref={box} className="relative">
      <button
        type="button"
        data-testid={prominent ? "request-chips-big" : "request-chips"}
        onClick={() => setOpen((v) => !v)}
        className={cn(
          prominent
            ? "h-10 rounded-lg bg-emerald-500 px-4 font-condensed text-lg font-semibold text-white shadow hover:brightness-110"
            : "rounded-lg border border-emerald-500/50 bg-emerald-500/10 px-3 py-1.5 text-xs font-semibold text-emerald-200 hover:bg-emerald-500/20",
        )}
      >
        申请筹码
      </button>
      {open && (
        <div
          className={cn(
            "absolute z-50 w-60 rounded-xl border border-emerald-400/50 bg-black/95 p-3 text-left shadow-2xl",
            prominent ? "bottom-12 left-0" : "right-0 top-10",
          )}
        >
          <p className="mb-2 text-xs text-slate-300">在别处付款后申请,管理员确认收款后批准。坐在桌上的直接上桌,不在桌上的进账户。</p>
          {err && <p className="mb-2 text-xs text-red-300">{err}</p>}
          <div className="grid grid-cols-3 gap-1.5">
            {presets.map((a) => (
              <button
                key={a}
                type="button"
                data-request-preset={a}
                onClick={() => send(a)}
                className="num h-9 rounded-lg bg-emerald-600/80 text-sm font-bold text-white hover:bg-emerald-500"
              >
                {formatChips(a)}
              </button>
            ))}
          </div>
          <div className="mt-2 flex gap-1.5">
            <input
              type="number"
              min={1}
              value={custom}
              onChange={(e) => setCustom(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && n > 0 && send(n)}
              placeholder="其他数额"
              aria-label="申请数额"
              className="num h-9 min-w-0 flex-1 rounded-lg border border-white/15 bg-white/5 px-2 text-sm text-white focus:border-emerald-400 focus:outline-none"
            />
            <button
              type="button"
              disabled={!(n > 0)}
              onClick={() => send(n)}
              className="h-9 rounded-lg bg-white/10 px-3 text-sm font-semibold text-white disabled:opacity-40"
            >
              申请
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
