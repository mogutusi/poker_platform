"use client"

import * as Popover from "@radix-ui/react-popover"
import { useEffect, useState } from "react"
import { submitTopUp } from "@/store/actions"
import { clearTopUpResult, topUpQuote, type RoomState } from "@/store/room"
import { fetchProfile } from "@/transport/rest"

type Quote = NonNullable<ReturnType<typeof topUpQuote>>

function TopUpForm({ state, quote, close }: { state: RoomState; quote: Quote; close: () => void }) {
  const scheduled = quote.reservation.amount
  const [draft, setDraft] = useState(scheduled ? String(scheduled) : "")
  const [balance, setBalance] = useState<number | "failed" | null>(null)
  const [error, setError] = useState("")
  useEffect(() => {
    let cancelled = false
    fetchProfile().then(profile => {
      if (!cancelled) setBalance(profile.nickname === state.me ? profile.points : "failed")
    }).catch(() => { if (!cancelled) setBalance("failed") })
    return () => { cancelled = true }
  }, [state.me, state.myRequestResult])

  const amount = Number(draft)
  const maximum = typeof balance === "number" ? Math.min(quote.limit, balance) : 0
  const valid = Number.isSafeInteger(amount) && amount > 0 && amount <= maximum
  const busy = state.buyInPending
  function send(value: number) {
    try {
      if (submitTopUp(quote, value)) close()
      else setError("筹码或预约已变化，请重新确认。")
    } catch {
      setError("补码请求未发出，请重试。")
    }
  }
  return (
    <form onSubmit={e => { e.preventDefault(); if (valid && amount !== scheduled && !busy) send(amount) }}>
      <div className="flex items-center justify-between">
        <h2 className="text-base font-bold text-ink">{quote.handId ? "预约补码" : "从账户补码"}</h2>
        <Popover.Close type="button" aria-label="关闭补码" className="size-7 rounded-lg text-xl hover:bg-white/10">×</Popover.Close>
      </div>
      <div className="mt-2 grid grid-cols-2 gap-1 tabular-nums text-muted-ink">
        <span>桌上筹码 <b className="text-ink">{quote.points.toLocaleString()}</b></span>
        <span>全桌最高 <b className="text-ink">{quote.highest.toLocaleString()}</b></span>
        <span>账户余额 <b className="text-ink">{typeof balance === "number" ? balance.toLocaleString() : "—"}</b></span>
        <span>可补 <b className="text-gold" data-testid="top-up-max">{typeof balance === "number" ? maximum.toLocaleString() : "—"}</b></span>
      </div>
      <div className="my-3 flex gap-2">
        <input
          type="number" inputMode="numeric" min={1} max={maximum} step={1}
          data-testid="top-up-amount" aria-label="补码金额" placeholder="输入补码金额"
          value={draft} onChange={e => { setDraft(e.target.value); setError("") }}
          aria-invalid={!!draft && !valid} disabled={busy}
          className="min-w-0 flex-1 rounded-lg border border-line bg-room px-2 text-base text-ink focus:border-gold aria-invalid:border-fold"
        />
        <button type="button" disabled={busy || maximum === 0} onClick={() => { setDraft(String(maximum)); setError("") }}
          className="h-10 rounded-lg border border-amber-400/40 px-3 font-semibold text-amber-200 disabled:opacity-40">补满</button>
      </div>
      <p className="leading-relaxed text-muted-ink">
        {quote.handId
          ? <>本手结束后扣分，最多补到结算时全桌最高。输光按房规买入 {state.buyInMin.toLocaleString()}–{state.buyInMax.toLocaleString()}，不足下限不扣分。离桌自动取消。</>
          : "确认后立即从账户扣分并加入桌上筹码。"}
      </p>
      <p role="status" className="mt-1 text-amber-200">
        {error || (balance === "failed" ? "余额读取失败，请重新打开。" : balance === null ? "读取余额中…"
          : !quote.limit ? "你的筹码已是全桌最高。" : !balance ? "账户余额不足。"
          : draft && !valid ? "请输入可补范围内的正整数。" : null)}
      </p>
      <div className="mt-3 flex gap-2">
        {scheduled > 0 && (
          <button type="button" data-testid="top-up-cancel" onClick={() => send(0)} disabled={busy}
            className="rounded-lg border border-line px-3 text-ink hover:bg-white/10 disabled:opacity-40">取消预约</button>
        )}
        <button type="submit" data-testid="top-up-submit" disabled={busy || !valid || amount === scheduled}
          className="h-10 flex-1 rounded-lg bg-gold px-2 text-sm font-bold text-primary-foreground hover:brightness-110 disabled:opacity-40">
          {quote.handId ? scheduled ? "修改预约" : "确认预约" : "立即补码"}
        </button>
      </div>
    </form>
  )
}

function TopUpButton({ state, quote }: { state: RoomState; quote: Quote }) {
  const [open, setOpen] = useState(false)
  const scheduled = quote.reservation.amount
  return (
    <Popover.Root open={open} onOpenChange={setOpen}>
      <Popover.Trigger type="button" data-testid="top-up-toggle" disabled={state.buyInPending}
        className="rounded-lg border border-amber-400/50 bg-amber-500/10 px-2 py-1 text-xs font-semibold text-amber-200 hover:bg-amber-500/20 disabled:opacity-50">
        {state.buyInPending ? "发送中…" : scheduled ? <>已预约 <span className="num">{scheduled.toLocaleString()}</span></> : "补码"}
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content align="end" sideOffset={8} collisionPadding={8} aria-label="补码"
          data-testid="top-up-panel"
          className="z-[60] max-h-[var(--radix-popover-content-available-height)] w-[min(20rem,94vw)] overflow-y-auto rounded-xl border border-amber-400/40 bg-panel p-4 text-xs text-ink shadow-2xl">
          <TopUpForm state={state} quote={quote} close={() => setOpen(false)} />
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  )
}

export default function TopUpControl({ state }: { state: RoomState }) {
  const quote = topUpQuote(state)
  const result = state.topUpResult
  useEffect(() => {
    if (!result) return
    const timer = setTimeout(() => clearTopUpResult(result), 7000)
    return () => clearTimeout(timer)
  }, [result])
  return (
    <>
      {quote && <TopUpButton key={JSON.stringify([state.room, quote.seat, quote.handId, quote.reservation.version])} state={state} quote={quote} />}
      {result && (
        <div role="status" data-testid="top-up-result"
          className="pointer-events-none absolute right-3 top-full mt-2 max-w-[90vw] rounded-lg border border-amber-400/40 bg-panel px-3 py-2 text-sm font-semibold text-amber-100 shadow-xl">
          {result.status === "cancelled" ? "已取消补码预约" : result.status === "skipped" ? "未补码，未扣分"
            : <>已补码 {result.amount.toLocaleString()}{result.requested > result.amount && `（预约 ${result.requested.toLocaleString()}）`}</>}
          {result.reason && <span className="block text-xs text-muted-ink">{result.reason}</span>}
        </div>
      )}
    </>
  )
}
