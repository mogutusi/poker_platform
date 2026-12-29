import { useCallback, useState } from "react"
import { ChevronDown, Smile } from "lucide-react"
import MemeImage from "@/components/table/MemeImage"
import { useMediaLibrary } from "@/store/useMedia"
import { isEmote } from "@/transport/media"
import { fetchEmoteUsage, type BoardPeriod, type BoardPosition, type EmoteUsageEntry } from "@/transport/rest"
import { MEMES, memeById } from "@/utils/memes"
import { cn } from "@/lib/utils"
import { Board, type Progress } from "./Board"

export default function EmoteUsage({ query, position, nickname }: {
  query: BoardPeriod
  position?: BoardPosition
  nickname?: string
}) {
  const load = useCallback((progress: Progress) => fetchEmoteUsage({ ...query, position, nickname }, progress),
    [query, position, nickname])
  return (
    <section data-testid={nickname === undefined ? "board-emote-usage" : "player-emote-usage"}
      className="min-w-0 space-y-2 rounded-xl border border-primary/20 bg-primary/[0.03] p-3">
      <h3 className="flex items-center gap-1.5 text-sm font-semibold text-primary">
        <Smile size={16} aria-hidden />{nickname === undefined ? "全桌热门表情" : "常用表情"}
      </h3>
      <Board load={load} retryLabel="重新加载表情">
        {({ entries }) => <EmoteCounts entries={entries} />}
      </Board>
      <p className="text-xs leading-5 text-muted-foreground">仅统计本次更新后，在已结算牌局中发送的表情。</p>
    </section>
  )
}

// 接口已按次数降序排列。并列很多时仍限制首屏图片数，展开后只挂载当前页。
const PAGE_SIZE = 6
export function usagePage(entries: EmoteUsageEntry[], page: number | null) {
  const highest = entries[0]?.count
  const tied = entries.filter(item => item.count === highest).length
  const preview = Math.min(3, tied)
  const start = (page ?? 0) * PAGE_SIZE
  return {
    tied,
    expandable: entries.length > preview,
    pages: Math.ceil(entries.length / PAGE_SIZE),
    visible: entries.slice(start, start + (page === null ? preview : PAGE_SIZE)),
  }
}

export function EmoteCounts({ entries }: { entries: EmoteUsageEntry[] }) {
  const [page, setPage] = useState<number | null>(null)
  const { library } = useMediaLibrary()
  if (!entries.length) return <p className="text-sm text-muted-foreground">暂无表情使用记录。</p>
  const { tied, expandable, pages, visible } = usagePage(entries, page)
  const control = "min-h-9 rounded-lg px-2 text-xs font-semibold text-primary hover:bg-primary/10 disabled:opacity-40"
  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-x-2 text-xs text-muted-foreground">
        <span>{tied > 1 ? `${tied} 款并列第一` : "使用最多"} · {entries[0].count.toLocaleString()} 次</span>
        {expandable && (
          <button type="button" aria-expanded={page !== null} onClick={() => setPage(page === null ? 0 : null)}
            className={cn(control, "flex items-center gap-1")}>
            {page === null ? `查看全部 ${entries.length} 款` : "收起"}
            <ChevronDown aria-hidden size={14} className={cn(page !== null && "rotate-180")} />
          </button>
        )}
      </div>
      <ol className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
        {visible.map(({ emote, count }) => {
          const meme = memeById(emote)
          const shared = isEmote(emote)
          const available = shared ? library?.emotes.some(item => item.id === emote) : MEMES.some(item => item.id === emote)
          const label = available || (shared && !library) ? meme.label : `表情已失效 · ${emote.slice(-5)}`
          return (
            <li key={emote} data-emote-id={emote}
              className={cn("flex min-w-0 items-center gap-2 rounded-lg bg-secondary/50 p-2",
                count === entries[0].count && "ring-1 ring-primary/35")}>
              <span className="grid size-11 shrink-0 place-items-center">
                {available ? <MemeImage meme={meme} size={44} /> : <Smile aria-hidden className="text-muted-foreground" />}
              </span>
              <span className="min-w-0 flex-1 break-words text-xs">{label}</span>
              <strong className="num text-sm tabular-nums">{count.toLocaleString()} 次</strong>
            </li>
          )
        })}
      </ol>
      {page !== null && pages > 1 && (
        <div className="flex items-center justify-center gap-3 text-xs text-muted-foreground">
          <button type="button" className={control} disabled={page === 0} onClick={() => setPage(page - 1)}>上一页</button>
          <span className="num">{page + 1} / {pages}</span>
          <button type="button" className={control} disabled={page + 1 === pages} onClick={() => setPage(page + 1)}>下一页</button>
        </div>
      )}
    </>
  )
}
