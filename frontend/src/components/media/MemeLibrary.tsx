"use client"

import { useEffect, useState } from "react"
import { ChevronLeft, ChevronRight, RefreshCw, Star, Trash2 } from "lucide-react"
import { cn } from "@/lib/utils"
import MemeImage from "@/components/table/MemeImage"
import { useMediaActions, useMediaLibrary } from "@/store/useMedia"
import { deleteEmote, setFavorite } from "@/transport/media"
import { sizeLabel } from "@/utils/mediaImage"
import { libraryMemes, MEMES, MEME_TABS, type MemeTab } from "@/utils/memes"
import MediaUpload from "./MediaUpload"

/** 设置页管理和牌桌快捷发送共用同一清单。仅挂载当前页图片。 */
export default function MemeLibrary({ onSend, cool }: { onSend?: (id: string) => void; cool?: boolean }) {
  const { library, failed, refresh } = useMediaLibrary()
  const actions = useMediaActions()
  const [tab, setTab] = useState<MemeTab>("全部")
  const [page, setPage] = useState(0)
  const [deleting, setDeleting] = useState("")
  const rows = libraryMemes(library, tab)
  const mine = new Set(library?.emotes.filter(item => item.mine).map(item => item.id))
  const favorites = new Set(library?.favorites)
  const pageSize = library?.limits.page_size ?? MEMES.length
  const pages = Math.max(1, Math.ceil(rows.length / pageSize))
  const current = Math.min(page, pages - 1)
  const compact = !!onSend

  useEffect(() => { void refresh?.() }, [refresh])

  return (
    <section aria-label="公共表情库" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className={cn("font-semibold text-primary", compact ? "text-sm" : "text-lg")}>公共表情库</h2>
        <div className="flex items-center gap-2">
          {library && <span className="text-xs text-muted-foreground">我的 {mine.size}/{library.quota}</span>}
          <button type="button" aria-label="刷新表情库" disabled={actions.busy}
            className="p-1 text-muted-foreground hover:text-primary" onClick={() => void refresh?.()}>
            <RefreshCw size={14} />
          </button>
        </div>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex gap-1 rounded-lg bg-white/5 p-1">
          {MEME_TABS.map(name => (
            <button key={name} type="button" aria-pressed={tab === name}
              className={cn("rounded-md px-2 py-1 text-xs", tab === name ? "bg-primary text-primary-foreground" : "text-slate-300 hover:text-white")}
              onClick={() => { setTab(name); setPage(0); setDeleting("") }}>{name}</button>
          ))}
        </div>
        {library && mine.size < library.quota && <MediaUpload kind="emote" limits={library.limits} label="上传表情" actions={actions}
          onSaved={() => { setTab("我的上传"); setPage(0) }} />}
      </div>
      {!compact && <p className="text-xs leading-5 text-muted-foreground">
        支持 JPG、PNG、WebP 静图{library && "（原图最多 " + sizeLabel(library.limits.max_source_bytes) + "）"}及 GIF、WebP 动图
        {library && "（最多 " + sizeLabel(library.limits.max_upload_bytes) + "、" + library.limits.max_frames + " 帧、" + library.limits.max_duration_ms / 1000 + " 秒）"}。
        发布后所有玩家均可使用，点击星标收藏，入座后可在牌桌发送。
      </p>}
      {failed && <p role="alert" className="text-xs text-amber-200">公共库读取失败，请刷新重试。内置表情仍可使用。</p>}
      {actions.message && <p role="status" className="text-xs text-amber-100">{actions.message}</p>}
      {deleting && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-rose-500/10 p-2 text-xs">
          <span>删除后所有玩家都无法再使用此表情。</span>
          <button type="button" className="font-semibold text-rose-200" disabled={actions.busy} onClick={async () => {
            await actions.run(() => deleteEmote(deleting), "作品已删除。")
            setDeleting("")
          }}>确认删除表情</button>
          <button type="button" disabled={actions.busy} onClick={() => setDeleting("")}>取消</button>
        </div>
      )}
      {!rows.length && <p className="rounded-lg bg-white/5 py-8 text-center text-sm text-slate-400">
        {tab === "收藏" ? "还没有收藏，点击星标收藏喜欢的表情。" : "还没有上传表情。"}
      </p>}
      <div key={tab + current} className={cn("grid grid-cols-4 gap-1.5", compact ? "max-h-[min(18rem,40vh)] overflow-y-auto sm:grid-cols-5" : "sm:grid-cols-7")}>
        {rows.slice(current * pageSize, (current + 1) * pageSize).map(m => {
          const favorite = favorites.has(m.id)
          const image = <><MemeImage meme={m} size={compact ? 46 : 60} />
            <span className="line-clamp-1 w-full break-all text-center text-[10px] leading-tight">{m.label}</span></>
          const imageClass = "flex w-full flex-col items-center gap-1 rounded-lg p-1"
          return (
            <div key={m.id} data-media-id={m.id} className="min-w-0 rounded-lg bg-white/[0.04] text-slate-300">
              {onSend ? (
                <button type="button" data-meme={m.id} disabled={cool} onClick={() => onSend(m.id)} title={m.label}
                  className={cn(imageClass, "hover:bg-white/10 disabled:opacity-40")}>{image}</button>
              ) : <div className={imageClass}>{image}</div>}
              <div className="flex items-center justify-center gap-1">
                <button type="button" aria-label={(favorite ? "取消收藏 " : "收藏 ") + m.label}
                  aria-pressed={favorite} disabled={actions.busy || !library}
                  className={cn("rounded-md p-1.5 hover:bg-white/10", favorite && "text-amber-300")}
                  onClick={() => void actions.run(() => setFavorite(m.id, !favorite), favorite ? "已取消收藏。" : "已收藏。")}>
                  <Star size={15} fill={favorite ? "currentColor" : "none"} />
                </button>
                {mine.has(m.id) && (
                  <button type="button" data-delete-emote={m.id} aria-label={"删除 " + m.label} disabled={actions.busy}
                    className="rounded-md p-1.5 text-rose-300 hover:bg-rose-500/15" onClick={() => setDeleting(m.id)}>
                    <Trash2 size={15} />
                  </button>
                )}
              </div>
            </div>
          )
        })}
      </div>
      {pages > 1 && (
        <div className="flex items-center justify-center gap-4 text-xs text-slate-300">
          <button type="button" aria-label="上一页表情" disabled={!current} className="p-1 disabled:opacity-30" onClick={() => setPage(current - 1)}><ChevronLeft size={16} /></button>
          {current + 1} / {pages}
          <button type="button" aria-label="下一页表情" disabled={current + 1 === pages} className="p-1 disabled:opacity-30" onClick={() => setPage(current + 1)}><ChevronRight size={16} /></button>
        </div>
      )}
    </section>
  )
}
