"use client"

import { useState } from "react"
import { type Meme } from "@/utils/memes"
import { isEmote } from "@/transport/media"
import { useMediaImage } from "@/store/useMedia"
import { cn } from "@/lib/utils"

/**
 * 一个表情的图:有 src 画图片(保持原比例,放进 size×size 的格子里),没有就画 emoji。
 * 方图(不是透明底贴纸)画成圆角卡片,带一圈细边和阴影,放在牌桌上也看得清边界。
 */
export default function MemeImage({ meme, size, className }: { meme: Meme; size: number; className?: string }) {
  const shared = useMediaImage(isEmote(meme.id) ? meme.id : null)
  const [failed, setFailed] = useState<string>()
  const src = meme.src ?? shared
  if (src && failed !== meme.id) {
    return (
      <span className={cn("flex items-center justify-center", className)} style={{ width: size, height: size }}>
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src={src}
          onError={() => setFailed(meme.id)}
          alt={meme.label}
          draggable={false}
          loading="lazy"
          className={cn("select-none object-contain", !meme.sticker && "rounded-lg ring-1 ring-white/25 shadow-lg")}
          style={{ maxWidth: size, maxHeight: size, width: "auto", height: "auto" }}
        />
      </span>
    )
  }
  return (
    <span role="img" aria-label={meme.label} className={cn("leading-none select-none", className)} style={{ fontSize: size * 0.85 }}>
      {meme.emoji ?? "💬"}
    </span>
  )
}
