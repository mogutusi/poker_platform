"use client"

import { Suspense, useEffect, useMemo, useState } from "react"
import { useSearchParams } from "next/navigation"
import { ChevronLeft, ChevronRight } from "lucide-react"
import AppNav from "@/components/AppNav"
import SessionView from "@/components/SessionView"
import { Card } from "@/components/ui/card"
import { cn } from "@/lib/utils"
import { useRoom } from "@/store/useRoom"
import { fetchProfile, type BoardPeriod } from "@/transport/rest"
import { BalanceRanking, Credits } from "./Funds"
import { MIN_MONTH, shiftMonth } from "./metrics"
import Rankings from "./Rankings"

const VIEWS = { all: "总榜", month: "月榜", balances: "余额排行", credits: "充值记录" }
type View = keyof typeof VIEWS
const views = Object.keys(VIEWS) as View[]

export default function LeaderboardPage() {
  return <SessionView><Suspense fallback={null}><Leaderboard /></Suspense></SessionView>
}

function Leaderboard() {
  const { me } = useRoom()
  const [profileName, setProfileName] = useState<string | null>(null)
  const requested = useSearchParams().get("view")
  const [view, setView] = useState<View>(() => views.find(v => v === requested) ?? "all")
  const [monthlyCredits, setMonthlyCredits] = useState(false)
  const [current, setCurrent] = useState("")
  const [month, setMonth] = useState<string>()
  const funds = view === "credits" || view === "balances"
  const monthly = funds ? monthlyCredits : view === "month"
  // 让服务器决定「本月」。首次请求无需依赖本机日期或时区。
  const query = useMemo<BoardPeriod>(() => monthly ? { period: "month", month } : { period: "all" }, [monthly, month])
  const props = { query, me: me ?? profileName, setCurrent }

  useEffect(() => {
    if (me) return
    let alive = true
    fetchProfile().then(p => alive && setProfileName(p.nickname)).catch(() => undefined)
    return () => { alive = false }
  }, [me])

  return (
    <div className="relative min-h-screen overflow-hidden bg-background text-foreground">
      <div aria-hidden className="pointer-events-none absolute inset-0 opacity-10">
        <div className="float absolute -top-4 left-10 text-8xl md:text-9xl">♠</div>
        <div className="float absolute right-10 top-20 text-7xl md:text-8xl" style={{ animationDelay: "0.5s" }}>♥</div>
        <div className="float absolute bottom-24 left-6 text-7xl md:text-8xl" style={{ animationDelay: "1s" }}>♣</div>
        <div className="float absolute -bottom-4 right-6 text-8xl md:text-9xl" style={{ animationDelay: "1.5s" }}>♦</div>
      </div>
      <main className="relative z-10 mx-auto flex w-full max-w-5xl flex-col gap-4 p-3 sm:p-6">
        <AppNav />
        <Card className="flex min-w-0 flex-col gap-4 border-2 border-primary/30 bg-card/95 p-3 shadow-xl sm:p-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <p className="text-xs uppercase tracking-[0.25em] text-muted-foreground">{funds ? "Balances" : "Leaderboard"}</p>
              <h1 className="text-xl font-semibold text-primary">{funds ? "公开资金" : "牌桌排行"}</h1>
            </div>
            <div role="tablist" aria-label="榜单与资金" className="grid w-full grid-cols-[1fr_1fr_1.3fr_1.3fr] rounded-lg border border-primary/40 p-0.5 sm:w-auto">
              {views.map(key => (
                <button key={key} role="tab" type="button" aria-selected={key === view} onClick={() => setView(key)}
                  className={cn("rounded-md px-1 py-2.5 text-xs sm:px-4 sm:text-sm",
                    key === view ? "bg-primary font-semibold text-primary-foreground" : "text-muted-foreground hover:bg-primary/10")}>
                  {VIEWS[key]}
                </button>
              ))}
            </div>
          </div>

          <p className="text-xs leading-5 text-muted-foreground">
            {view === "credits" ? "按到账时间倒序展示，时间为北京时间。开服初始发放单独标注，不计入充值金额和次数。"
              : view === "balances" ? "当前总余额为账户余额与最近一次结算后桌上筹码之和。时段只影响充值金额和次数，开服初始发放不计入充值。"
              : "默认按已结算牌局的净盈亏排名。月榜按北京时间自然月统计。"}
          </p>

          {funds && (
            <div role="group" aria-label="充值时段" className="flex items-center gap-2 text-sm">
              <span>充值时段</span>
              {[false, true].map(byMonth => (
                <button key={String(byMonth)} type="button" aria-pressed={monthlyCredits === byMonth} onClick={() => setMonthlyCredits(byMonth)}
                  className={cn("rounded-lg px-4 py-2", monthlyCredits === byMonth ? "bg-primary/15 text-primary ring-1 ring-primary/40" : "text-muted-foreground")}>
                  {byMonth ? "按月" : "全部"}
                </button>
              ))}
            </div>
          )}
          {monthly && current && <MonthPicker month={month ?? current} current={current} setMonth={setMonth} />}
          {view === "balances" ? <BalanceRanking {...props} /> : view === "credits" ? <Credits {...props} /> : <Rankings {...props} />}
        </Card>
      </main>
    </div>
  )
}

function MonthPicker({ month, current, setMonth }: { month: string; current: string; setMonth: (month?: string) => void }) {
  function select(value: string) {
    if (/^\d{4}-(0[1-9]|1[0-2])$/.test(value) && value >= MIN_MONTH && value <= current) {
      setMonth(value === current ? undefined : value)
    }
  }
  const style = "grid h-10 min-w-8 place-items-center rounded-md border border-primary/40 text-primary disabled:opacity-30"
  return (
    <div className="flex min-w-0 items-center gap-1.5">
      <button type="button" aria-label="上个月" disabled={month <= MIN_MONTH} className={style} onClick={() => select(shiftMonth(month, -1))}><ChevronLeft size={16} /></button>
      <input type="month" aria-label="统计月份（北京时间）" className="h-10 min-w-0 flex-1 rounded-md border border-primary/40 bg-card px-1 text-sm [color-scheme:dark] sm:max-w-52 sm:px-3"
        min={MIN_MONTH} max={current} value={month} onChange={event => select(event.target.value)} />
      <button type="button" aria-label="下个月" disabled={month >= current} className={style} onClick={() => select(shiftMonth(month, 1))}><ChevronRight size={16} /></button>
      <button type="button" disabled={month === current} className="h-10 shrink-0 px-2 text-sm text-primary disabled:opacity-50" onClick={() => setMonth()}>本月</button>
    </div>
  )
}
