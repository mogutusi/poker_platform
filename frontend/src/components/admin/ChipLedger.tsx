"use client"

// 管理员的筹码账本(只读):每一笔批准过的申请——谁、什么时候、加了多少、加到了哪;以及每个人累计(对账用)。
// 加筹码只走「玩家申请 → 管理员批准」(0116),这里不能直接加。

import { useCallback, useEffect, useState } from "react"
import { fetchChipGrants, type ChipGrantRow, type ChipGrantTotal } from "@/transport/rest"
import { formatChips } from "@/utils/poker"
import type { RoomState } from "@/store/room"

const WHERE: Record<string, string> = { seat: "上桌", after_hand: "手后上桌", account: "账户" }

export default function ChipLedger({ state }: { state: RoomState }) {
  const [open, setOpen] = useState(false)
  const [data, setData] = useState<{ grants: ChipGrantRow[]; totals: ChipGrantTotal[] } | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const load = useCallback(() => {
    setErr(null)
    fetchChipGrants(200)
      .then(setData)
      .catch(() => setErr("账本加载失败"))
  }, [])
  useEffect(() => {
    if (open) load()
  }, [open, load])
  // 有新的加筹码就刷新一下账本(稍等一下,落库是批量的)
  const lastNotice = state.chipNotices.at(-1)?.at
  const pendingCount = state.chipRequests.length
  useEffect(() => {
    if (!open) return
    const t = setTimeout(load, 1500)
    return () => clearTimeout(t)
  }, [open, lastNotice, pendingCount, load])

  return (
    <>
      <button
        type="button"
        data-testid="chip-ledger-open"
        onClick={() => setOpen((v) => !v)}
        className="rounded-lg border border-emerald-500/50 bg-emerald-500/10 px-3 py-1.5 text-xs font-semibold text-emerald-200 hover:bg-emerald-500/20"
      >
        筹码账本
      </button>
      {open && (
        <div className="fixed right-4 top-16 z-50 flex max-h-[80vh] w-[380px] flex-col rounded-2xl border border-emerald-500/40 bg-black/95 p-4 text-sm shadow-2xl">
          <div className="mb-3 flex items-center justify-between">
            <p className="font-condensed text-lg font-bold text-emerald-200">筹码账本 · 管理员</p>
            <button type="button" onClick={() => setOpen(false)} className="px-1 text-lg leading-none text-slate-400 hover:text-white" aria-label="关闭账本">
              ×
            </button>
          </div>

          {err && <p className="mb-2 text-xs text-red-300">{err}</p>}
          {data && (
            <div className="min-h-0 flex-1 overflow-y-auto">
              <p className="mb-1 text-xs uppercase tracking-widest text-slate-500">每人累计</p>
              <div className="mb-3 flex flex-wrap gap-1.5">
                {data.totals.length === 0 && <span className="text-xs text-slate-500">还没有记录</span>}
                {data.totals.map((t) => (
                  <span key={t.nickname} className="rounded-full bg-white/10 px-2 py-0.5 text-xs text-slate-200">
                    {t.nickname} <b className="num text-emerald-300">{formatChips(t.total)}</b>
                    <span className="text-slate-500"> ×{t.count}</span>
                  </span>
                ))}
              </div>
              <p className="mb-1 text-xs uppercase tracking-widest text-slate-500">记录(新 → 旧)</p>
              <table className="w-full text-xs">
                <tbody>
                  {data.grants.map((g, i) => (
                    <tr key={i} data-ledger-row={`${g.nickname}:${g.amount}`} className="border-t border-white/5">
                      <td className="py-1 pr-2 text-slate-500">
                        {new Date(g.created_at).toLocaleString(undefined, { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" })}
                      </td>
                      <td className="py-1 pr-2 font-semibold text-white">{g.nickname}</td>
                      <td className="num py-1 pr-2 text-right font-bold text-emerald-300">+{formatChips(g.amount)}</td>
                      <td className="py-1 text-slate-400">{WHERE[g.applied]}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </>
  )
}
