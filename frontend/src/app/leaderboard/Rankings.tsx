import { useCallback, useState } from "react"
import { ChevronDown, MessageCircle, Spade } from "lucide-react"
import { cn } from "@/lib/utils"
import {
  BOARD_POSITIONS, fetchLeaderboardStats, type BaseMetric, type BoardPeriod, type BoardPosition, type PublicStatsEntry, type RankOrder,
} from "@/transport/rest"
import { Board, EndNote, Player, Rank, RankOrderPicker, type Progress } from "./Board"
import EmoteUsage from "./EmoteUsage"
import { displayMetric, GROUPS, isRatio, leaders, METRICS, RATIO_OPTIONS, RIVAL_METRICS, sortMetric, type RatioView } from "./metrics"

const metricNotes: Partial<Record<BaseMetric, string>> = {
  avg_think_seconds: "从轮到玩家行动算到服务器处理操作，包含网络延迟。自动操作和发两次投票不计入。",
  seven_deuce_wins: "开启 7-2 奖励时，拿 2 和 7 赢得底池就算一手。奖励为零也算，每手只计一次。",
}

export default function Rankings({ query, me, setCurrent }: {
  query: BoardPeriod
  me: string | null
  setCurrent: (month: string) => void
}) {
  const [metric, setMetric] = useState<BaseMetric>("net")
  const [mode, setMode] = useState<RatioView>("pct")
  const [position, setPosition] = useState<BoardPosition | "">("")
  const [order, setOrder] = useState<RankOrder>("desc")
  const load = useCallback((progress: Progress) =>
    fetchLeaderboardStats({
      ...query, metric: sortMetric(metric, mode), order, position: position || undefined, full: true,
    }, progress), [query, metric, mode, position, order])

  return (
    <>
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-[10rem_minmax(0,1fr)]">
        <select aria-label="牌桌位置" value={position} onChange={e => setPosition(e.target.value as BoardPosition | "")}
          className="h-10 min-w-0 rounded-lg border border-primary/40 bg-card px-3 text-sm text-primary">
          <option value="">全部位置</option>
          {BOARD_POSITIONS.map(key => <option key={key} value={key}>位置 · {key}</option>)}
        </select>
        <RankOrderPicker metric={metric} setMetric={value => { setMetric(value as BaseMetric); setMode("pct") }} order={order} setOrder={setOrder}>
          {GROUPS.map(group => (
            <optgroup key={group.title} label={group.title}>
              {group.keys.map(key => <option key={key} value={key}>{METRICS[key]}</option>)}
            </optgroup>
          ))}
        </RankOrderPicker>
      </div>
      {isRatio(metric) && (
        <div role="group" aria-label="比例指标口径" className="grid grid-cols-3 gap-1 rounded-lg bg-secondary/50 p-1">
          {(Object.keys(RATIO_OPTIONS) as RatioView[]).map(key => (
            <button type="button" key={key} aria-pressed={mode === key} onClick={() => setMode(key)}
              className={cn("rounded-md py-2 text-sm", mode === key ? "bg-primary/20 font-semibold text-primary" : "text-muted-foreground")}>
              {RATIO_OPTIONS[key]}
            </button>
          ))}
        </div>
      )}
      <EmoteUsage query={query} position={position || undefined} />
      <Board load={load} setCurrent={setCurrent}>
        {({ entries, truncated }) => entries.length === 0 ? (
          <p data-testid="leaderboard-empty" className="p-8 text-center text-sm text-muted-foreground">
            {position ? `所选时段暂无 ${position} 位置的牌局记录。` : query.period === "all" ? "首手结算后就能看到排行。" : "这个月还没有结算的牌局。"}
          </p>
        ) : (
          <>
            <Highlights rows={entries} truncated={truncated} />
            <p className="text-xs leading-5 text-muted-foreground">
              点击玩家昵称，查看常用表情、发送次数和其他公开数据。相同成绩并列，无样本显示「—」。
              {metricNotes[metric]}
              <span className="block">
                赢谁最多、输谁最多按两人累计净输赢计算。多人赢牌时，按各赢家的盈利比例估算。
                {position && `只统计榜上玩家坐在 ${position} 的牌局，对手位置不限。`}
                {metric === "most_lost_to" && "按净输金额大小排序，降序时输得最多的排在前面。"}
              </span>
            </p>
            <ol data-testid="leaderboard-list" className="divide-y divide-white/10">
              {entries.map(row => <PlayerRow key={row.nickname} row={row} metric={metric} mode={mode} me={me}
                query={query} position={position || undefined} />)}
            </ol>
            {truncated && <EndNote count={entries.length} />}
          </>
        )}
      </Board>
    </>
  )
}

function Highlights({ rows, truncated }: { rows: PublicStatsEntry[]; truncated: boolean }) {
  const awards = [
    { key: "hands", title: "最勤快", Icon: Spade },
    { key: "emotes_per_hand", title: "表情王", Icon: MessageCircle },
  ] as const
  return (
    <div className="flex flex-wrap gap-3" data-testid="board-highlights">
      {awards.map(({ key, title, Icon }) => {
        const winners = leaders(rows, key)
        if (!winners.length) return null
        const value = displayMetric(winners[0], key)
        return (
          <div key={key} className="min-w-0 flex-1 basis-56 rounded-xl bg-gradient-to-r from-primary/10 to-primary/[0.03] px-3 py-2.5 ring-1 ring-primary/25">
            <div className="mb-1 flex items-center gap-1.5 text-xs text-primary">
              <Icon size={14} aria-hidden />{truncated && "榜内"}{title}
              {winners.length > 1 && <span>· {winners.length} 人并列</span>}
            </div>
            <div className="flex flex-wrap items-baseline justify-between gap-x-2">
              <span className="min-w-0 break-all text-sm font-semibold">{winners.map(e => e.nickname).join("、")}</span>
              <span className="num text-sm font-bold">{value.text} {key === "hands" ? "手" : "次/手"}</span>
            </div>
            {key === "emotes_per_hand" && <p className="mt-1 break-all text-xs text-muted-foreground">
              {winners.map(row => (winners.length > 1 ? row.nickname + " " : "") + displayMetric(row, key).sample).join(" · ")}
            </p>}
          </div>
        )
      })}
    </div>
  )
}

function RivalSummary({ row }: { row: PublicStatsEntry }) {
  return (
    <span data-testid="rival-summary" className="order-last grid w-full grid-cols-2 gap-2 text-xs lg:order-none lg:w-72 lg:gap-4">
      {RIVAL_METRICS.map(key => {
        const { text, sample, color } = displayMetric(row, key)
        return (
          <span key={key} className="min-w-0 rounded-md bg-secondary/30 px-2 py-1 lg:bg-transparent lg:p-0">
            <span className="block text-muted-foreground">{METRICS[key]}</span>
            <span className="flex items-baseline gap-1">
              {sample && <span title={sample} className="truncate">{sample}</span>}
              <span className={cn("num text-sm font-semibold", color)}>{text}</span>
            </span>
          </span>
        )
      })}
    </span>
  )
}

function PlayerRow({ row, metric, mode, me, query, position }: {
  row: PublicStatsEntry; metric: BaseMetric; mode: RatioView; me: string | null
  query: BoardPeriod; position?: BoardPosition
}) {
  const [open, setOpen] = useState(false)
  const value = displayMetric(row, metric, mode)
  const secondary = metric === "net" ? "win_rate" : "net"
  return (
    <li data-testid="leaderboard-row" className={cn("rounded-lg", row.nickname === me && "bg-primary/10")}>
      <button type="button" aria-expanded={open} className="flex w-full flex-wrap items-center gap-2 rounded-lg px-1 py-3 text-left hover:bg-white/5 sm:gap-4 sm:px-3 lg:flex-nowrap"
        onClick={() => setOpen(!open)}>
        <Rank rank={row.rank} />
        <Player name={row.nickname} me={me}>
          <span className="mt-0.5 block text-xs text-muted-foreground">{row.summary.hands.toLocaleString()} 手</span>
        </Player>
        {metric !== "most_won_from" && metric !== "most_lost_to" && <RivalSummary row={row} />}
        <span className="hidden w-28 text-right text-xs text-muted-foreground sm:block">
          {METRICS[secondary]}<span className="num block text-sm text-card-foreground">{displayMetric(row, secondary).text}</span>
        </span>
        <span className="max-w-[44%] text-right sm:w-44">
          <span className="hidden text-xs text-muted-foreground sm:block">{METRICS[metric]}{mode === "pct" ? "" : ` · ${RATIO_OPTIONS[mode]}`}</span>
          <strong className={cn("num block break-all text-base", value.color)}>{value.text}</strong>
          {value.sample && <span className="block break-all text-[11px] text-muted-foreground">{value.sample}</span>}
        </span>
        <ChevronDown aria-hidden size={15} className={cn("shrink-0 text-primary transition-transform", open && "rotate-180")} />
      </button>
      {open && (
        <div data-testid="public-details" className="space-y-3 px-1 pb-4 sm:px-4">
          <p className="break-all text-sm font-semibold text-primary">{row.nickname} · 公开数据</p>
          <EmoteUsage query={query} position={position} nickname={row.nickname} />
          {GROUPS.map(({ title, keys }) => (
            <section key={title}>
              <h3 className="mb-1.5 text-xs font-semibold text-primary">{title}</h3>
              <dl className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-4">
                {keys.map(key => {
                  const item = displayMetric(row, key)
                  return (
                    <div key={key} className={cn("rounded-lg bg-secondary/40 p-2.5", metric === key && "ring-1 ring-primary/60")}>
                      <dt className="break-words text-xs text-muted-foreground">{METRICS[key]}</dt>
                      <dd className={cn("num mt-1 break-all text-base font-bold", item.color)}>{item.text}</dd>
                      {item.sample && <dd className="break-all text-[11px] text-muted-foreground">{item.sample}</dd>}
                    </div>
                  )
                })}
              </dl>
            </section>
          ))}
          <p className="text-xs leading-5 text-muted-foreground">
            比例下方列出达成次数 / 机会数。AF 为翻牌后下注与加注次数 / 跟注次数。仅统计有相应记录的牌局。
          </p>
        </div>
      )}
    </li>
  )
}
