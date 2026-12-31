"use client"

import { useEffect, useRef, useState } from "react"
import { Smile } from "lucide-react"
import Avatar from "@/components/Avatar"
import MemeImage from "@/components/table/MemeImage"
import { cn } from "@/lib/utils"
import { useMediaLibrary } from "@/store/useMedia"
import { isEmote } from "@/transport/media"
import {
  fetchEmoteUsage,
  fetchLeaderboard,
  fetchLeaderboardStats,
  type EmoteUsageEntry,
  type LeaderboardEntry,
  type PublicStatsEntry,
} from "@/transport/rest"
import { MEMES, memeById } from "@/utils/memes"
import { displayMetric } from "@/app/leaderboard/metrics"

export interface PlayerHudSnapshot {
  stats: Map<string, PublicStatsEntry>
  balances: Map<string, LeaderboardEntry>
  emotes: Map<string, EmoteUsageEntry[]>
}

export function emptyHudSnapshot(): PlayerHudSnapshot {
  return { stats: new Map(), balances: new Map(), emotes: new Map() }
}

const signed = new Intl.NumberFormat("zh-CN", { signDisplay: "exceptZero", maximumFractionDigits: 0 })

export function formatVsMe(vsMe: number | null | undefined): { text: string; cls: string } {
  if (vsMe == null || vsMe === 0) return { text: "0", cls: "text-muted-ink" }
  return {
    text: signed.format(vsMe),
    cls: vsMe > 0 ? "text-emerald-300" : "text-rose-300",
  }
}

interface TablePlayerCardProps {
  nickname: string
  me: string | null
  seatPoints?: number
  /** Changes whenever a hand settles so cached public totals refresh lazily on next view. */
  handVersion: unknown
  onClose: () => void
}

export default function TablePlayerCard({
  nickname,
  me,
  seatPoints,
  handVersion,
  onClose,
}: TablePlayerCardProps) {
  const cardRef = useRef<HTMLDivElement>(null)
  const cacheRef = useRef<{ version: unknown; data: PlayerHudSnapshot; loadedBoard: boolean }>({
    version: handVersion,
    data: emptyHudSnapshot(),
    loadedBoard: false,
  })
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)
  const [, bump] = useState(0)
  const { library } = useMediaLibrary()

  // Reset per-hand cache when a new hand finishes settling
  if (cacheRef.current.version !== handVersion) {
    cacheRef.current = { version: handVersion, data: emptyHudSnapshot(), loadedBoard: false }
  }

  useEffect(() => {
    let alive = true
    const current = cacheRef.current
    const needBoard = !current.loadedBoard
    const needEmotes = !current.data.emotes.has(nickname)
    if (!needBoard && !needEmotes) {
      setLoading(false)
      setError(false)
      return
    }
    setLoading(true)
    setError(false)
    const tasks: Promise<void>[] = []
    if (needBoard) {
      tasks.push(
        Promise.all([
          fetchLeaderboardStats({ period: "all", full: true }),
          fetchLeaderboard({ period: "all", full: true }).catch(() => null),
        ]).then(([board, bal]) => {
          if (!alive) return
          current.data.stats = new Map(board.entries.map((e) => [e.nickname, e]))
          if (bal) current.data.balances = new Map(bal.entries.map((e) => [e.nickname, e]))
          current.loadedBoard = true
        }),
      )
    }
    if (needEmotes) {
      tasks.push(
        fetchEmoteUsage({ period: "all", nickname })
          .then((res) => {
            if (!alive) return
            current.data.emotes.set(nickname, res.entries.slice(0, 3))
          })
          .catch(() => {
            if (alive) current.data.emotes.set(nickname, [])
          }),
      )
    }
    Promise.all(tasks)
      .then(() => {
        if (!alive) return
        setLoading(false)
        bump((n) => n + 1)
      })
      .catch(() => {
        if (!alive) return
        setError(true)
        setLoading(false)
      })
    return () => {
      alive = false
    }
  }, [nickname, handVersion])

  // Escape or pointerdown outside card (excluding seat plates, which toggle/switch directly) dismisses
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose()
    }
    const onPointer = (e: PointerEvent) => {
      const target = e.target as Element | null
      if (!target || cardRef.current?.contains(target)) return
      if (target.closest("[data-player-inspect]")) return
      onClose()
    }
    window.addEventListener("keydown", onKey)
    document.addEventListener("pointerdown", onPointer)
    return () => {
      window.removeEventListener("keydown", onKey)
      document.removeEventListener("pointerdown", onPointer)
    }
  }, [onClose])

  const entry = cacheRef.current.data.stats.get(nickname)
  const balance = cacheRef.current.data.balances.get(nickname)
  const topEmotes = cacheRef.current.data.emotes.get(nickname) ?? []
  const isSelf = nickname === me
  const vs = formatVsMe(entry?.vs_me)

  return (
    <section
      ref={cardRef}
      role="dialog"
      aria-label={`${nickname} 的公开数据`}
      data-testid="table-player-card"
      data-inspected-player={nickname}
      className="table-player-card panel deal-in w-[17rem] max-w-[calc(100vw-16px)] p-3 text-xs shadow-2xl"
    >
      {/* Header: Avatar + Name + Rank + Close */}
      <div className="flex items-center gap-2.5">
        <div className="size-9 shrink-0 overflow-hidden rounded-full border border-primary/60 bg-black/50">
          <Avatar name={nickname} size={36} className="size-full" />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5">
            <p title={nickname} className="truncate text-sm font-bold text-gold">
              {nickname}
            </p>
            {isSelf && <span className="shrink-0 rounded bg-gold/15 px-1 py-px text-[10px] font-semibold text-gold">你</span>}
            {entry?.rank != null && (
              <span className="num shrink-0 rounded bg-white/10 px-1.5 py-px text-[10px] font-bold text-ink">
                总榜 #{entry.rank}
              </span>
            )}
          </div>
          <p className="num mt-0.5 truncate text-[11px] text-muted-ink">
            {seatPoints !== undefined && <>在桌 <span className="text-ink">{seatPoints.toLocaleString()}</span></>}
            {balance && (
              <>
                {seatPoints !== undefined && " · "}
                总余额 <span className="text-ink">{balance.total_points.toLocaleString()}</span>
              </>
            )}
          </p>
        </div>
        <button
          type="button"
          aria-label="关闭玩家卡片"
          onClick={onClose}
          className="rounded px-1.5 py-0.5 text-base leading-none text-muted-ink hover:bg-white/10 hover:text-ink"
        >
          ×
        </button>
      </div>

      {error ? (
        <p className="mt-2.5 rounded-md bg-fold/15 px-2.5 py-2 text-center text-[11px] text-[#ff9aa2]">
          暂时无法读取公开数据
        </p>
      ) : loading && !cacheRef.current.loadedBoard ? (
        <p className="mt-2.5 py-3 text-center text-[11px] text-muted-ink">正在加载公开数据…</p>
      ) : !entry ? (
        <p className="mt-2.5 rounded-md bg-white/[0.04] px-2.5 py-2 text-center text-[11px] text-muted-ink">
          暂无已结算牌局记录
        </p>
      ) : (
        <div className="mt-2.5 space-y-2">
          {/* Head-to-head banner for opponents */}
          {!isSelf && (
            <div
              data-testid="table-player-vs-me"
              className="flex items-center justify-between rounded-lg bg-white/[0.06] px-2.5 py-1.5 ring-1 ring-white/10"
            >
              <span className="text-[11px] text-muted-ink">我对 TA 净输赢</span>
              <strong className={cn("num text-sm font-bold", vs.cls)}>{vs.text}</strong>
            </div>
          )}

          {/* Compact 3x2 core public metrics */}
          <dl className="grid grid-cols-3 gap-1.5">
            {(
              [
                ["净盈亏", displayMetric(entry, "net")],
                ["胜率", displayMetric(entry, "win_rate")],
                ["总手数", { text: `${entry.summary.hands.toLocaleString()} 手` }],
                ["平均思考", { text: entry.avg_think_seconds == null ? "—" : `${entry.avg_think_seconds.toFixed(1)}s` }],
                ["27 赢牌", displayMetric(entry, "seven_deuce_wins")],
                ["表情/手", { text: entry.emotes_per_hand == null ? "—" : entry.emotes_per_hand.toFixed(2), sample: entry.emote_hands ? `${entry.emotes} 次` : undefined }],
              ] as const
            ).map(([label, item]) => (
              <div key={label} className="rounded-md bg-black/35 px-2 py-1.5 ring-1 ring-white/5">
                <dt className="truncate text-[10px] text-muted-ink">{label}</dt>
                <dd className={cn("num mt-0.5 truncate text-xs font-bold", "color" in item && item.color ? item.color : "text-ink")}>
                  {item.text}
                </dd>
                {"sample" in item && item.sample && (
                  <dd className="num truncate text-[9px] text-muted-ink">{item.sample}</dd>
                )}
              </div>
            ))}
          </dl>

          {/* Biggest victim / nemesis single compact row */}
          {(entry.most_won_from || entry.most_lost_to) && (
            <div className="grid grid-cols-2 gap-1.5 text-[11px]">
              <div className="min-w-0 rounded-md bg-black/25 px-2 py-1">
                <span className="block text-[10px] text-muted-ink">赢谁最多</span>
                {entry.most_won_from ? (
                  <span className="flex items-baseline justify-between gap-1">
                    <span className="truncate text-ink">{entry.most_won_from.nickname}</span>
                    <span className="num shrink-0 font-semibold text-emerald-300">+{entry.most_won_from.amount.toLocaleString()}</span>
                  </span>
                ) : (
                  <span className="text-muted-ink">—</span>
                )}
              </div>
              <div className="min-w-0 rounded-md bg-black/25 px-2 py-1">
                <span className="block text-[10px] text-muted-ink">输谁最多</span>
                {entry.most_lost_to ? (
                  <span className="flex items-baseline justify-between gap-1">
                    <span className="truncate text-ink">{entry.most_lost_to.nickname}</span>
                    <span className="num shrink-0 font-semibold text-rose-300">-{entry.most_lost_to.amount.toLocaleString()}</span>
                  </span>
                ) : (
                  <span className="text-muted-ink">—</span>
                )}
              </div>
            </div>
          )}

          {/* Top 3 emotes mini strip */}
          {topEmotes.length > 0 && (
            <div className="flex items-center gap-1.5 rounded-md bg-black/25 px-2 py-1">
              <span className="shrink-0 text-[10px] text-muted-ink">常用表情</span>
              <div className="flex min-w-0 flex-1 items-center justify-end gap-2">
                {topEmotes.map(({ emote, count }) => {
                  const meme = memeById(emote)
                  const shared = isEmote(emote)
                  const available = shared
                    ? library?.emotes.some((item) => item.id === emote)
                    : MEMES.some((item) => item.id === emote)
                  return (
                    <span key={emote} title={`${meme.label} · ${count} 次`} className="flex items-center gap-1">
                      <span className="grid size-5 place-items-center">
                        {available ? <MemeImage meme={meme} size={20} /> : <Smile size={14} className="text-muted-ink" />}
                      </span>
                      <span className="num text-[10px] font-semibold text-ink">×{count}</span>
                    </span>
                  )
                })}
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  )
}
