"use client"

// 表情按钮(0126):点开一格一格的表情,点一个就发出去(全桌在你座位上看到)。
// 服务器限速(连发 3 个,之后每 2 秒一个);这里再挡一下,1 秒内不让连点。
// 底下的「屏蔽表情」只管自己这台浏览器看不看别人的表情。

import { useEffect, useRef, useState } from "react"
import MemeLibrary from "@/components/media/MemeLibrary"
import { sendEmote } from "@/store/actions"
import { memesHidden, setMemesHidden } from "@/utils/memes"

const COOLDOWN_MS = 1000

export default function MemePicker({ onHiddenChange }: { onHiddenChange?: (hidden: boolean) => void }) {
  const [open, setOpen] = useState(false)
  const [hidden, setHidden] = useState(false)
  const [cool, setCool] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  const [left, setLeft] = useState(0)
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
    const position = () => {
      if (!box.current) return
      const rect = box.current.getBoundingClientRect()
      const width = Math.min(384, window.innerWidth - 24)
      setLeft(Math.max(12, Math.min(rect.left + (rect.width - width) / 2, window.innerWidth - 12 - width)) - rect.left)
    }
    position()
    window.addEventListener("resize", position)
    document.addEventListener("mousedown", close)
    return () => {
      document.removeEventListener("mousedown", close)
      window.removeEventListener("resize", position)
    }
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
          style={{ left }}
          className="absolute bottom-12 z-50 max-h-[70dvh] w-[384px] max-w-[calc(100vw-24px)] overflow-y-auto rounded-xl border border-line bg-black/95 p-3 shadow-2xl"
        >
          <MemeLibrary onSend={pick} cool={cool} />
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
