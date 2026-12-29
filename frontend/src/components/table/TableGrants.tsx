"use client"

import * as Popover from "@radix-ui/react-popover"
import { useEffect, useRef, useState } from "react"
import RequestChips from "@/components/RequestChips"
import ChipLedger from "@/components/admin/ChipLedger"
import ChipRequests from "@/components/admin/ChipRequests"
import DirectGrant from "@/components/admin/DirectGrant"
import { loadChipRequests } from "@/store/actions"
import { clearRequestResult, type RoomState } from "@/store/room"
import { fetchRecipients, type GrantRecipient } from "@/transport/wallet"
import { RestError } from "@/transport/rest"

function GrantManager({ state }: { state: RoomState }) {
  const [players, setPlayers] = useState<GrantRecipient[]>([])
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  const [notice, setNotice] = useState("")
  const [refresh, setRefresh] = useState(0)
  const sending = useRef(false)
  const result = state.lastManagedGrant
  const count = state.chipRequests.length

  // 有新申请、已处理或已到账时重新读取可选对象和额度，正在填写的内容保留。
  useEffect(() => {
    if (!open) return
    let cancelled = false
    fetchRecipients().then((rows) => {
      if (cancelled) return
      setFailed(false)
      setPlayers(rows.sort((a, b) => Number(b.in_room) - Number(a.in_room)))
    }).catch(() => { if (!cancelled) setFailed(true) })
    return () => { cancelled = true }
  }, [open, state.chipRequests, refresh])

  async function submit(task: () => Promise<string>) {
    if (sending.current) return false
    sending.current = true
    setBusy(true)
    setNotice("")
    try {
      setNotice(await task())
      return true
    } catch (error) {
      setNotice(error instanceof RestError && error.status === 409
        ? "未能发放，请核对持有上限和待处理申请。"
        : "未能确认发放结果，请核对筹码账本。重试时请保持填写内容不变。")
      return false
    } finally {
      sending.current = false
      setBusy(false)
      setRefresh((n) => n + 1)
    }
  }

  return (
    <Popover.Root open={open} onOpenChange={(next) => {
      setOpen(next)
      if (next) void loadChipRequests(true).catch(() => setFailed(true))
    }}>
      <Popover.Trigger data-testid="table-grants" type="button"
        className="rounded-lg border border-emerald-500/50 bg-emerald-500/10 px-2 py-1 text-xs font-semibold text-emerald-200 hover:bg-emerald-500/20">
        积分管理
        {count > 0 && <span className="ml-1 rounded-full bg-emerald-400 px-1.5 text-black" aria-label={`${count} 条待批`}>{count}</span>}
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content aria-label="积分管理" align="end" sideOffset={8} collisionPadding={8}
          className="z-[65] max-h-[var(--radix-popover-content-available-height)] w-[min(24rem,94vw)] space-y-3 overflow-y-auto rounded-xl border border-emerald-500/40 bg-panel px-3 pb-3 text-sm text-ink shadow-2xl">
          <div className="sticky top-0 z-10 flex items-center justify-between gap-2 bg-panel pt-3 pb-1">
            <h2 className="mr-auto text-base font-bold text-emerald-200">积分管理</h2>
            <ChipLedger state={state} />
            <Popover.Close aria-label="关闭积分管理" className="size-7 rounded-lg text-xl hover:bg-white/10">×</Popover.Close>
          </div>
          {notice && <p role="status" className="break-all text-amber-200">{notice}</p>}
          {result && (
            <p data-testid="last-managed-grant" className="break-all text-xs text-emerald-200">
              最近处理 #{result.id} · {result.nickname} · {result.amount.toLocaleString()} 积分
              {result.outcome === "approved" ? "已到账" : result.outcome === "rejected" ? "未发放" : "已撤回"}
            </p>
          )}
          {failed && <p role="alert">玩家数据未更新，请重新打开积分管理。</p>}
          <ChipRequests state={state} />
          <DirectGrant players={players} limit={state.grantFunds?.holding_limit ?? 0} disabled={busy || failed || !state.grantFunds} submit={submit} />
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  )
}

export default function TableGrants({ state }: { state: RoomState }) {
  const result = state.myRequestResult
  useEffect(() => {
    if (!state.me || state.connection !== "open") return
    const load = () => void loadChipRequests(state.isAdmin).catch(() => undefined)
    load()
    const poll = setInterval(load, 20_000)
    return () => clearInterval(poll)
  }, [state.me, state.connection, state.isAdmin, result])
  useEffect(() => {
    if (!result) return
    const timer = setTimeout(clearRequestResult, 8000)
    return () => clearTimeout(timer)
  }, [result])
  return (
    <>
      <RequestChips state={state} />
      {state.isAdmin && <GrantManager state={state} />}
      {result && (
        <p role="status" data-testid="my-request-result"
          className="pointer-events-none absolute right-3 top-full mt-2 max-w-[90vw] rounded-lg border border-emerald-400/40 bg-panel px-3 py-2 text-sm font-semibold text-emerald-100 shadow-xl">
          {result.outcome === "approved" ? <>账户 +{result.amount.toLocaleString()} 积分已到账</> : <>申请 {result.amount.toLocaleString()} 积分被拒绝</>}
        </p>
      )}
    </>
  )
}
