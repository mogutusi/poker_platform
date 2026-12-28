import { type Meme } from "@/utils/memes"
import { cn } from "@/lib/utils"

/** 一个表情的图:有 src 画图片,没有画 emoji。size 是边长(px)。 */
export default function MemeImage({ meme, size, className }: { meme: Meme; size: number; className?: string }) {
  if (meme.src) {
    // eslint-disable-next-line @next/next/no-img-element
    return <img src={meme.src} alt={meme.label} width={size} height={size} draggable={false} className={cn("object-contain", className)} style={{ width: size, height: size }} />
  }
  return (
    <span role="img" aria-label={meme.label} className={cn("leading-none select-none", className)} style={{ fontSize: size * 0.85 }}>
      {meme.emoji}
    </span>
  )
}
