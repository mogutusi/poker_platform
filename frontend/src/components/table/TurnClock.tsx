"use client"

// 行动倒计时:挂在正在行动的座位下面,一条渐短的进度条 + 最后 15 秒的读秒。
// 只是展示——到点了怎么处理(能过牌就过牌,否则弃牌)由服务器裁定,前端不发任何东西。

import { useEffect, useState } from "react"
import { cn } from "@/lib/utils"

export default function TurnClock({
  startedAt,
  total,
  className,
}: {
  /** 这一回合开始的本地时刻(ms) */
  startedAt: number
  /** 总时长(秒),服务器给的 action_timeout */
  total: number
  className?: string
}) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 200)
    return () => clearInterval(t)
  }, [startedAt])
  const left = Math.max(0, total - (now - startedAt) / 1000)
  const frac = total > 0 ? left / total : 0
  const urgent = left <= 10
  return (
    <div data-turn-clock={Math.ceil(left)} className={cn("pointer-events-none flex w-full items-center gap-1", className)}>
      <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-black/70 ring-1 ring-white/10">
        <div
          className={cn(
            "h-full rounded-full transition-[width] duration-200 ease-linear",
            frac > 0.5 ? "bg-emerald-400" : frac > 0.22 ? "bg-amber-400" : "bg-red-500",
            urgent && "animate-pulse",
          )}
          style={{ width: `${frac * 100}%` }}
        />
      </div>
      <span
        className={cn(
          "num min-w-[22px] rounded bg-black/75 px-1 text-center text-[10px] font-bold leading-4",
          urgent ? "text-red-300" : "text-slate-200",
        )}
      >
        {Math.ceil(left)}s
      </span>
    </div>
  )
}
