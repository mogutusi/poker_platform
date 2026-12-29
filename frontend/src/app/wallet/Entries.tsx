import { useState } from "react"
import { Button } from "@/components/ui/button"
import { fetchWallet, type WalletEntry } from "@/transport/wallet"

const KINDS: Record<string, string> = {
  initial_credit: "开户初始积分",
  grant: "申请积分", direct_grant: "直接发放", withdrawal: "提现扣款", settlement: "牌局结算",
  BuyIn: "买入", LeaveRoom: "离桌", Cleanup: "离线清桌", SetUserStatus: "座位变更", refund: "退回筹码",
}

export default function Entries({ entries }: { entries: WalletEntry[] }) {
  const [older, setOlder] = useState<WalletEntry[]>([])
  const [end, setEnd] = useState(false)
  const [loading, setLoading] = useState(false)
  const [failed, setFailed] = useState(false)
  const rows = [...entries, ...older]

  async function loadMore() {
    const last = rows.at(-1)
    if (!last || loading) return
    setLoading(true)
    setFailed(false)
    try {
      const next = await fetchWallet(last.id)
      setOlder((previous) => [...previous, ...next.entries])
      setEnd(next.entries.length < 50)
    } catch {
      setFailed(true)
    } finally {
      setLoading(false)
    }
  }

  return (
    <section className="min-w-0 rounded-2xl border border-primary/25 bg-card/95 p-5">
      <h2 className="text-lg font-semibold">我的余额流水</h2>
      <p className="mt-1 text-xs leading-5 text-muted-foreground">净变动按账户和桌上筹码合计计算。买入只改变分配，总额不变。</p>
      {rows.length === 0 && <p className="mt-5 text-sm text-muted-foreground">暂无流水。</p>}
      <ol className="mt-3 divide-y divide-white/10">
        {rows.map((row) => (
          <li key={row.id} className="space-y-1 py-3 text-sm" data-wallet-kind={row.kind}>
            <div className="flex items-baseline justify-between gap-2">
              <span className="break-all font-semibold">{KINDS[row.kind] ?? row.kind}</span>
              <strong className={row.amount < 0 ? "num text-rose-300" : row.amount ? "num text-emerald-300" : "num"}>
                {row.amount > 0 && "+"}{row.amount.toLocaleString()}
              </strong>
            </div>
            <div className="flex flex-wrap justify-between gap-1 text-xs text-muted-foreground">
              <time dateTime={row.created_at}>{new Date(row.created_at).toLocaleString()}</time>
              <span>账户 {row.points.toLocaleString()} · 桌上 {row.table_points.toLocaleString()}</span>
            </div>
            {row.reference && <div className="break-all text-xs text-muted-foreground">关联单号 {row.reference}</div>}
          </li>
        ))}
      </ol>
      {failed && <p className="text-sm text-amber-200">未能加载更早的流水，请重试。</p>}
      {entries.length === 50 && !end && (
        <Button variant="outline" className="mt-3 w-full" disabled={loading} onClick={loadMore}>
          {loading ? "加载中…" : "加载更早的流水"}
        </Button>
      )}
    </section>
  )
}
