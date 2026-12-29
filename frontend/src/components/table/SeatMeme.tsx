"use client"

// 座位上的表情(0126):收到 emote_shown 就在这个人座位上方弹出来,3 秒后淡出。
// 同一个人连发,n 变了就重新播一遍。

import { useEffect, useState } from "react"
import MemeImage from "@/components/table/MemeImage"
import { memeById } from "@/utils/memes"

export const MEME_SHOW_MS = 3000

export default function SeatMeme({ emote }: { emote: { id: string; n: number } | undefined }) {
  const [shown, setShown] = useState<{ id: string; n: number } | null>(null)
  useEffect(() => {
    if (!emote) { setShown(null); return }
    setShown(emote)
    const t = setTimeout(() => setShown(null), MEME_SHOW_MS)
    return () => clearTimeout(t)
  }, [emote])
  if (!shown) return null
  const meme = memeById(shown.id)
  return (
    <div
      key={shown.n}
      data-seat-meme={shown.id}
      className="meme-life pointer-events-none absolute bottom-0 right-full z-40 mr-1"
    >
      <div className="meme-pop">
        <div className={`meme-${meme.anim ?? "pop"} drop-shadow-[0_4px_10px_rgba(0,0,0,0.6)]`}>
          <MemeImage meme={meme} size={84} />
        </div>
      </div>
    </div>
  )
}
