"use client"

// 申请加筹码(0116):在别处付了钱,在这里开一张申请,管理员收到钱后批准才加上。
// 仅在大厅申请，批准后入账户。待批期间可以撤回，发放中不可撤回。

import { useEffect, useRef, useState } from "react"
import { cancelChipRequest, requestChips } from "@/store/actions"
import type { RoomState } from "@/store/room"
import { formatChips } from "@/utils/poker"
import { chipAmount, MAX_GRANT } from "@/utils/chips"

export default function RequestChips({
  state,
  capacity = MAX_GRANT,
}: {
  state: RoomState
  capacity?: number
}) {
  const [open, setOpen] = useState(false)
  const [custom, setCustom] = useState("")
  const [err, setErr] = useState<string | null>(null)
  const [sending, setSending] = useState(false)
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
    if (mine || state.grantIssuing || state.grantInRoom) setOpen(false)
  }, [mine, state.grantIssuing, state.grantInRoom])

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

  if (state.grantIssuing) return <p className="text-xs text-amber-200">正在发放到账户，请稍候</p>
  if (state.grantInRoom) return <p className="text-xs text-amber-200">离开房间后可申请筹码</p>

  // 0128:固定三档 2000 / 5000 / 10000(也可以填别的数)
  const presets = [2000, 5000, 10000]
  const maximum = Math.min(capacity, MAX_GRANT)
  const n = chipAmount(custom, maximum)
  const send = (amount: number) => {
    if (sending || amount > maximum) return
    setSending(true)
    setErr(null)
    requestChips(amount)
      .then(() => setCustom(""))
      .catch((e: { status?: number }) => setErr(e?.status === 409
        ? "请确认已离房，并核对账户上限、待批申请和提现状态。"
        : "未确认申请结果，请稍后查看钱包。"))
      .finally(() => setSending(false))
  }
  return (
    <div ref={box} className="relative">
      <button
        type="button"
        data-testid="request-chips"
        onClick={() => setOpen((v) => !v)}
        className="rounded-lg border border-emerald-500/50 bg-emerald-500/10 px-3 py-1.5 text-xs font-semibold text-emerald-200 hover:bg-emerald-500/20"
      >
        申请筹码
      </button>
      {open && (
        <div
          className="absolute z-50 w-60 rounded-xl border border-emerald-400/50 bg-black/95 p-3 text-left shadow-2xl right-0 top-10"
        >
          <p className="mb-2 text-xs text-slate-300">请付款后申请，筹码管理员确认后只发至账户。待批和发放期间无法入房。</p>
          {capacity < MAX_GRANT && <p className="mb-2 text-xs text-amber-200">当前账户最多可再加 {maximum.toLocaleString()}。</p>}
          {err && <p className="mb-2 text-xs text-red-300">{err}</p>}
          <div className="grid grid-cols-3 gap-1.5">
            {presets.map((a) => (
              <button
                key={a}
                type="button"
                data-request-preset={a}
                disabled={sending || a > maximum}
                onClick={() => send(a)}
                className="num h-9 rounded-lg bg-emerald-600/80 text-sm font-bold text-white hover:bg-emerald-500 disabled:opacity-40"
              >
                {formatChips(a)}
              </button>
            ))}
          </div>
          <div className="mt-2 flex gap-1.5">
            <input
              type="number"
              min={1}
              max={maximum}
              value={custom}
              onChange={(e) => setCustom(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && n !== null && send(n)}
              placeholder="其他数额"
              aria-label="申请数额"
              className="num h-9 min-w-0 flex-1 rounded-lg border border-white/15 bg-white/5 px-2 text-sm text-white focus:border-emerald-400 focus:outline-none"
            />
            <button
              type="button"
              disabled={sending || n === null}
              onClick={() => n !== null && send(n)}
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
