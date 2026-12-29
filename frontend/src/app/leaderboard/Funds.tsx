import { useCallback, useState } from "react"
import { cn } from "@/lib/utils"
import {
  fetchLeaderboard, fetchLeaderboardCredits, type BalanceMetric, type BoardPeriod, type PublicCredits, type RankOrder,
} from "@/transport/rest"
import { Board, EndNote, Player, Rank, RankOrderPicker, Retry } from "./Board"
import { BALANCES } from "./metrics"

interface Props {
  query: BoardPeriod
  me: string | null
  setCurrent: (month: string) => void
}

const metrics = Object.keys(BALANCES) as BalanceMetric[]

export function BalanceRanking({ query, me, setCurrent }: Props) {
  const [metric, setMetric] = useState<BalanceMetric>("total_points")
  const [order, setOrder] = useState<RankOrder>("desc")
  const load = useCallback(() => fetchLeaderboard({ ...query, metric, order, full: true }), [query, metric, order])

  return (
    <>
      <RankOrderPicker metric={metric} setMetric={key => setMetric(key as BalanceMetric)} order={order} setOrder={setOrder}>
        {metrics.map(key => <option key={key} value={key}>{BALANCES[key]}</option>)}
      </RankOrderPicker>
      <Board load={load} setCurrent={setCurrent}>
        {({ total_points, entries, truncated }) => (
          <>
            <div className="flex flex-wrap items-baseline justify-between gap-1 rounded-lg bg-primary/10 px-4 py-3">
              <span className="text-sm">全服当前总余额</span>
              <strong className="num break-all text-xl text-primary" data-testid="balance-total">{total_points.toLocaleString()}</strong>
            </div>
            {entries.length === 0 && <p className="p-4 text-center text-sm text-muted-foreground">暂无余额记录。</p>}
            <ol className="divide-y divide-white/10">
              {entries.map(row => (
                <li key={row.nickname} data-testid="balance-row"
                  className={cn("rounded-lg px-1 py-3 sm:px-3", row.nickname === me && "bg-primary/10")}>
                  <div className="flex items-center gap-2">
                    <Rank rank={row.rank} />
                    <Player name={row.nickname} me={me} />
                    <div className="max-w-[44%] text-right">
                      <p className="text-xs text-muted-foreground">{BALANCES[metric]}</p>
                      <strong className="num break-all text-primary">{row[metric].toLocaleString()}</strong>
                    </div>
                  </div>
                  <dl className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 rounded-lg bg-black/15 p-2 text-xs sm:grid-cols-4">
                    {metrics.filter(key => key !== metric).map(key => (
                      <div key={key} className="flex flex-wrap justify-between gap-1 sm:flex-col">
                        <dt className="text-muted-foreground">{BALANCES[key]}</dt>
                        <dd className="num break-all">{row[key].toLocaleString()}</dd>
                      </div>
                    ))}
                  </dl>
                </li>
              ))}
            </ol>
            {truncated && <EndNote count={entries.length} />}
          </>
        )}
      </Board>
    </>
  )
}

const kindLabel = { initial_credit: "开服初始发放", grant: "申请充值", direct_grant: "直接发放" }
const beijing = new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "medium", timeZone: "Asia/Shanghai" })

export function Credits({ query, me, setCurrent }: Props) {
  const load = useCallback(() => fetchLeaderboardCredits(query), [query])
  return (
    <Board load={load} setCurrent={setCurrent}>
      {first => <CreditList first={first} me={me} />}
    </Board>
  )
}

function CreditList({ first, me }: { first: PublicCredits; me: string | null }) {
  const [rows, setRows] = useState(first.entries)
  const [before, setBefore] = useState(first.next_before)
  const [status, setStatus] = useState<"idle" | "loading" | "error">("idle")

  async function more() {
    if (status === "loading" || before === null) return
    setStatus("loading")
    try {
      // 首次按本月查看时也固定服务器返回的月份，翻页跨月不拼接两个时段。
      const query: BoardPeriod = first.month ? { period: "month", month: first.month } : { period: "all" }
      const next = await fetchLeaderboardCredits({ ...query, before })
      setRows(previous => [...previous, ...next.entries])
      setBefore(next.next_before)
      setStatus("idle")
    } catch {
      setStatus("error")
    }
  }

  if (!rows.length) return <p className="p-5 text-center text-sm text-muted-foreground">所选时段暂无充值记录。</p>
  return (
    <>
      <ol className="divide-y divide-white/10" data-testid="credit-list">
        {rows.map(row => (
          <li key={row.id} className="flex items-center gap-2 py-3 text-sm sm:px-3" data-credit-kind={row.kind}>
            <Player name={row.nickname} me={me}>
              <time dateTime={row.created_at} className="mt-0.5 block text-xs text-muted-foreground">{beijing.format(new Date(row.created_at))}</time>
            </Player>
            <span className="text-right">
              <strong className="num block text-emerald-300">+{row.amount.toLocaleString()}</strong>
              <span className="block text-xs text-muted-foreground">{kindLabel[row.kind]}</span>
            </span>
          </li>
        ))}
      </ol>
      {status === "error" ? <Retry onClick={more} /> : before !== null && (
        <button type="button" className="rounded-lg border border-primary/40 p-2 text-sm text-primary" disabled={status === "loading"} onClick={more}>
          {status === "loading" ? "加载中…" : "加载更早的充值记录"}
        </button>
      )}
    </>
  )
}
