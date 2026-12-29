import { useEffect, useState, type ReactNode } from "react"
import { ArrowDownWideNarrow, ArrowUpNarrowWide } from "lucide-react"
import Avatar from "@/components/Avatar"
import { cn } from "@/lib/utils"
import type { RankOrder } from "@/transport/rest"

export type Progress = (percent: number) => boolean
type Load<T> = (progress: Progress) => Promise<T>

/** 请求标识随筛选条件改变。不同指标/月份间不复用旧数据，组件卸载后停止轮询。 */
export function Board<T extends { current_month: string }>({ load, setCurrent, retryLabel, children }: {
  load: Load<T>
  setCurrent?: (month: string) => void
  retryLabel?: string
  children: (result: T) => ReactNode
}) {
  const [attempt, retry] = useState(0)
  const [state, setState] = useState<{ load: Load<T>; data?: T; progress?: number; error?: boolean }>()

  useEffect(() => {
    let alive = true
    load(progress => {
      if (alive) setState({ load, progress })
      return alive
    })
      .then(data => {
        if (!alive) return
        setCurrent?.(data.current_month)
        setState({ load, data })
      })
      .catch(() => alive && setState({ load, error: true }))
    return () => { alive = false }
  }, [load, attempt, setCurrent])

  if (state?.load === load) {
    if (state.error) return <Retry label={retryLabel} onClick={() => { setState(undefined); retry(n => n + 1) }} />
    if (state.data !== undefined) return children(state.data)
  }

  return (
    <p role="status" className="p-8 text-center text-sm text-muted-foreground">
      {state?.load === load && state.progress !== undefined ? `正在汇总历史牌局 · ${state.progress}%` : "正在加载…"}
    </p>
  )
}

export function Retry({ onClick, label = "重试" }: { onClick: () => void; label?: string }) {
  return (
    <div role="alert" className="p-4 text-center text-sm text-amber-200">
      暂时无法加载数据。
      <button type="button" className="ml-2 rounded border border-primary/40 px-3 py-1.5 text-primary" onClick={onClick}>{label}</button>
    </div>
  )
}

export function RankOrderPicker({ metric, setMetric, order, setOrder, children }: {
  metric: string
  setMetric: (metric: string) => void
  order: RankOrder
  setOrder: (order: RankOrder) => void
  children: ReactNode
}) {
  const desc = order === "desc"
  const Icon = desc ? ArrowDownWideNarrow : ArrowUpNarrowWide
  return (
    <div className="flex min-w-0 items-center gap-2">
      <select aria-label="排名指标" value={metric} onChange={ev => setMetric(ev.target.value)}
        className="h-10 min-w-0 flex-1 rounded-lg border border-primary/40 bg-card px-3 text-sm font-semibold text-primary">
        {children}
      </select>
      <button type="button" className="flex h-10 shrink-0 items-center gap-1.5 rounded-lg border border-primary/40 px-3 text-sm text-primary hover:bg-primary/10"
        onClick={() => setOrder(desc ? "asc" : "desc")}>
        <Icon size={16} aria-hidden />
        {desc ? "降序" : "升序"}
      </button>
    </div>
  )
}

export function Rank({ rank }: { rank: number | null }) {
  const medal = rank === 1 ? "from-amber-300 to-amber-600" : rank === 2 ? "from-slate-200 to-slate-400" : rank === 3 ? "from-orange-300 to-orange-700" : ""
  return (
    <span className={cn("num flex h-7 w-8 shrink-0 items-center justify-center rounded-md text-xs font-bold tabular-nums",
      medal ? "bg-gradient-to-b text-black" : "text-muted-foreground", medal)}>
      {rank === null ? "—" : `#${rank}`}
    </span>
  )
}

export function Player({ name, me, children }: { name: string; me: string | null; children?: ReactNode }) {
  return (
    <span className="flex min-w-0 flex-1 items-center gap-2">
      <Avatar name={name} size={32} className="h-8 w-8 shrink-0 rounded-full ring-1 ring-primary/40" />
      <span className="min-w-0">
        <span className="flex items-center gap-1.5">
          <span title={name} className="truncate text-sm font-semibold">{name}</span>
          {name === me && <span className="text-[10px] text-primary">你</span>}
        </span>
        {children}
      </span>
    </span>
  )
}

export function EndNote({ count }: { count: number }) {
  return <p className="py-2 text-center text-xs text-muted-foreground">仅显示当前排序的前 {count} 人。</p>
}
