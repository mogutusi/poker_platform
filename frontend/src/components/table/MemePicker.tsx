"use client"

// 表情按钮(0126):点开一格一格的表情,点一个就发出去(全桌在你座位上看到)。
// 服务器限速(连发 3 个,之后每 2 秒一个);这里再挡一下,1 秒内不让连点。
// 底下的「屏蔽表情」只管自己这台浏览器看不看别人的表情。

import { useEffect, useRef, useState } from "react"
import MemeImage from "@/components/table/MemeImage"
import { sendEmote } from "@/store/actions"
import { MEMES, memesHidden, setMemesHidden } from "@/utils/memes"
import { cn } from "@/lib/utils"

const COOLDOWN_MS = 1000

export default function MemePicker({ onHiddenChange }: { onHiddenChange?: (hidden: boolean) => void }) {
  const [open, setOpen] = useState(false)
  const [hidden, setHidden] = useState(false)
  const [cool, setCool] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const h = memesHidden()
    setHidden(h)
    onHiddenChange?.(h)
  }, [onHiddenChange])
  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener("mousedown", close)
    return () => document.removeEventListener("mousedown", close)
  }, [open])

  const pick = (id: string) => {
    if (cool) return
    sendEmote(id)
    setOpen(false)
    setCool(true)
    setTimeout(() => setCool(false), COOLDOWN_MS)
  }

  return (
    <div ref={box} className="relative">
      <button
        type="button"
        data-testid="meme-button"
        onClick={() => setOpen((v) => !v)}
        aria-label="表情"
        title="发表情"
        className="flex h-10 w-10 items-center justify-center rounded-lg border border-line bg-panel/80 text-lg hover:border-muted-ink"
      >
        😀
      </button>
      {open && (
        <div
          data-testid="meme-panel"
          className="absolute bottom-12 left-1/2 z-50 w-[23rem] max-w-[90vw] -translate-x-1/2 rounded-xl border border-line bg-black/95 p-2 shadow-2xl"
        >
          <div className="grid max-h-[19rem] grid-cols-5 gap-1 overflow-y-auto pr-1">
            {MEMES.map((m) => (
              <button
                key={m.id}
                type="button"
                data-meme={m.id}
                disabled={cool}
                onClick={() => pick(m.id)}
                title={m.label}
                className={cn(
                  "flex min-w-0 flex-col items-center gap-1 rounded-lg p-1 text-[10px] leading-tight text-slate-300 hover:bg-white/10",
                  cool && "opacity-40",
                )}
              >
                <MemeImage meme={m} size={48} />
                <span className="line-clamp-2 w-full break-all text-center">{m.label}</span>
              </button>
            ))}
          </div>
          <label className="mt-2 flex cursor-pointer items-center gap-2 border-t border-white/10 px-1 pt-2 text-xs text-slate-300">
            <input
              type="checkbox"
              data-testid="meme-hide"
              checked={hidden}
              onChange={(e) => {
                setHidden(e.target.checked)
                setMemesHidden(e.target.checked)
                onHiddenChange?.(e.target.checked)
              }}
            />
            屏蔽别人的表情
          </label>
        </div>
      )}
    </div>
  )
}
