"use client"

// 发牌动画里的一张牌(0122):从桌心(荷官位)飞到某个座位,牌背朝上。轮到它之前看不见,飞的时候看得见,
// 落地那一刻消失——同一时刻座位上那张牌正好出现,看起来就是「这张牌落到了他面前」。纯展示。
// 动画用 CSS(见 globals.css 的 deal-fly),起止点以桌面百分比通过 CSS 变量传进去。

import PokerCard from "@/components/PokerCard"
import type { Card as UiCard } from "@/types/poker"

interface Point {
  left: number
  top: number
}

export default function FlyingCard({
  from,
  to,
  delay,
  duration,
  card,
}: {
  from: Point
  to: Point
  delay: number
  duration: number
  /** 只用来占位(画的是牌背) */
  card: UiCard
}) {
  return (
    <div
      data-flying-card
      className="deal-fly pointer-events-none absolute z-30"
      style={
        {
          "--fx": `${from.left}%`,
          "--fy": `${from.top}%`,
          "--tx": `${to.left}%`,
          "--ty": `${to.top}%`,
          animationDuration: `${duration}ms`,
          animationDelay: `${delay}ms`,
        } as React.CSSProperties
      }
    >
      <PokerCard card={card} isHidden size="sm" className="rounded-md shadow-lg" />
    </div>
  )
}
