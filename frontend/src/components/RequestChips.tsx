"use client"

import * as Popover from "@radix-ui/react-popover"
import { useEffect, useState } from "react"
import { cancelChipRequest, loadChipRequests, requestChips } from "@/store/actions"
import type { RoomState } from "@/store/room"
import { chipAmount, MAX_GRANT } from "@/utils/chips"

export default function RequestChips({ state, busted = false }: { state: RoomState; busted?: boolean }) {
  const [open, setOpen] = useState(false)
  const [custom, setCustom] = useState("")
  const [err, setErr] = useState("")
  const [sending, setSending] = useState(false)
  const mine = state.chipRequests.find((r) => r.nickname === state.me)
  const funds = state.grantFunds
  const maximum = Math.min(funds?.grant_capacity ?? 0, MAX_GRANT)
  const n = chipAmount(custom, maximum)

  useEffect(() => {
    if (mine || state.grantIssuing) setOpen(false)
  }, [mine, state.grantIssuing])

  if (!state.me) return null

  const submit = async (amount: number | null) => {
    if (sending || (amount !== null && amount > maximum)) return
    setSending(true)
    setErr("")
    try {
      if (amount === null) await cancelChipRequest()
      else await requestChips(amount)
      setCustom("")
      setOpen(false)
    } catch (e) {
      setErr((e as { status?: number })?.status === 409
        ? "请核对剩余额度和申请状态。"
        : "暂时无法确认结果，请先核对申请和余额。")
      await loadChipRequests(state.isAdmin).catch(() => undefined)
    } finally {
      setSending(false)
    }
  }

  // 输光时提供靠近买入按钮的快捷入口，待批与撤回只在顶栏展示一次。
  if (busted && (mine || state.grantIssuing)) return null
  if (mine) {
    return (
      <div data-testid="my-chip-request" className="flex flex-wrap items-center gap-1 rounded-lg border border-amber-400/50 bg-amber-500/10 px-2 py-1 text-xs text-amber-100">
        待批 <b className="num">+{mine.amount.toLocaleString()}</b>
        <button type="button" disabled={sending} onClick={() => void submit(null)} className="rounded px-1 text-amber-300 hover:underline disabled:opacity-50">
          撤回
        </button>
        {err && <span role="alert">{err}</span>}
      </div>
    )
  }
  if (state.grantIssuing) return <p role="status" className="text-xs text-amber-200">积分发放中</p>

  return (
    <Popover.Root open={open} onOpenChange={(next) => {
      setOpen(next)
      if (next) {
        setErr("")
        void loadChipRequests(state.isAdmin).catch(() => setErr("未能更新额度，请重新打开。"))
      }
    }}>
      <Popover.Trigger
        type="button"
        data-testid={busted ? "busted-request" : "request-chips"}
        disabled={sending}
        className="rounded-lg border border-emerald-500/50 bg-emerald-500/10 px-2 py-1 text-xs font-semibold text-emerald-200 hover:bg-emerald-500/20 disabled:opacity-50"
      >
        申请积分
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content align="end" sideOffset={8} collisionPadding={8} aria-label="申请积分"
          className="z-[65] max-h-[var(--radix-popover-content-available-height)] w-[min(19rem,94vw)] overflow-y-auto rounded-xl border border-emerald-400/50 bg-panel p-4 text-left text-xs text-ink shadow-2xl">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-bold text-emerald-200">申请积分</h2>
            <Popover.Close type="button" aria-label="关闭申请积分" className="size-7 rounded-lg text-xl hover:bg-white/10">×</Popover.Close>
          </div>
          <p className="my-2 leading-relaxed text-muted-ink">
            {state.operationMode === "live" && "请付款后申请。"}筹码管理员批准后，积分只到账户。上桌请另点补码或买入。
          </p>
          {funds?.points != null ? (
            <p className="mb-2 text-amber-200">账户余额 {funds.points.toLocaleString()} · 可申请 {maximum.toLocaleString()}</p>
          ) : !err && <p className="mb-2">正在读取账户…</p>}
          {err && <p role="alert" className="mb-2 text-red-300">{err}</p>}
          <div className="grid grid-cols-3 gap-1.5">
            {[2000, 5000, 10000].map((a) => (
              <button key={a} type="button" data-request-preset={a} disabled={sending || a > maximum}
                onClick={() => void submit(a)}
                className="num h-9 rounded-lg bg-emerald-600/80 text-sm font-bold text-white hover:bg-emerald-500 disabled:opacity-40">
                {a.toLocaleString()}
              </button>
            ))}
          </div>
          <form className="mt-2 flex gap-1.5" onSubmit={(e) => { e.preventDefault(); if (n !== null) void submit(n) }}>
            <input
              type="text" inputMode="numeric" value={custom}
              onChange={(e) => setCustom(e.target.value)}
              placeholder="其他数额" aria-label="申请数额" disabled={sending}
              className="num h-9 min-w-0 flex-1 rounded-lg border border-white/15 bg-white/5 px-2 text-base text-white focus:border-emerald-400 focus:outline-none"
            />
            <button type="submit" disabled={sending || n === null}
              className="h-9 rounded-lg bg-emerald-600 px-3 text-sm font-semibold text-white disabled:opacity-40">
              申请
            </button>
          </form>
          {custom && n === null && <p className="mt-2 text-amber-200">请输入额度内的正整数。</p>}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  )
}
