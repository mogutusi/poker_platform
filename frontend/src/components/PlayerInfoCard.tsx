"use client"

import { cn } from "@/lib/utils"
import Image from "next/image"
import chipsImg from "@/pics/casino-chips.png"
import Avatar from "@/components/Avatar"
import type { SeatReadiness } from "@/store/room"

const seatLabels = {
  ready: { label: "已准备", color: "text-emerald-300" },
  waiting: { label: "未准备", color: "text-amber-200" },
  out: { label: "暂离", color: "text-slate-300" },
  offline: { label: "离线", color: "text-red-300" },
  "buy-in": { label: "待买入", color: "text-sky-300" },
} satisfies Record<SeatReadiness, { label: string; color: string }>

interface PlayerInfoCardProps {
  player: {
    id: string
    name: string
    points?: number
    readiness?: SeatReadiness | null
    firstToShow?: boolean
  }
  isButton?: boolean
  isCurrentPlayer?: boolean
  /** During play the whole plate dims. Between hands keep the next status readable. */
  folded?: boolean
  /** Position this hand (BTN, SB, BB, UTG, …), shown as a badge on the corner. */
  position?: string
  /** Optional click handler on the poker table to inspect this player's public stats card. */
  onInspect?: () => void
  inspected?: boolean
  className?: string
}

export default function PlayerInfoCard({
  player,
  isButton = false,
  isCurrentPlayer = false,
  folded = false,
  position,
  onInspect,
  inspected = false,
  className,
}: PlayerInfoCardProps) {
  const status = player.readiness && seatLabels[player.readiness]
  return (
    <div
      role={onInspect ? "button" : undefined}
      tabIndex={onInspect ? 0 : undefined}
      aria-label={onInspect ? `查看 ${player.name} 的公开数据` : undefined}
      aria-expanded={onInspect ? inspected : undefined}
      data-player-inspect={onInspect ? player.name : undefined}
      onClick={onInspect}
      onKeyDown={
        onInspect
          ? (e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault()
                onInspect()
              }
            }
          : undefined
      }
      className={cn(
        "player-plate relative bg-black/80 backdrop-blur-md border-2 rounded-lg p-2 shadow-2xl transition-all duration-300",
        onInspect && "cursor-pointer hover:border-amber-300/80 focus-visible:outline-2 focus-visible:outline-amber-300",
        inspected && "ring-2 ring-amber-300 border-amber-300",
        isCurrentPlayer && !inspected && "ring-2 ring-green-500/70 ring-offset-2 ring-offset-black/50",
        isCurrentPlayer && !inspected && "border-green-500",
        !isCurrentPlayer && !inspected && isButton && "border-primary/70",
        !isCurrentPlayer && !inspected && !isButton && "border-primary/50",
        folded && !inspected && "border-slate-500/60 ring-0",
        folded && !status && "grayscale opacity-60",
        status && "py-1",
        className
      )}
      style={{
        boxShadow: isCurrentPlayer && !folded
          ? "0 0 20px rgba(34, 197, 94, 0.6), 0 4px 12px rgba(0, 0, 0, 0.8)"
          : "0 4px 12px rgba(0, 0, 0, 0.6)",
      }}
    >
      {(folded || player.firstToShow) && (
        <div
          data-fold-tag={folded || undefined}
          data-first-to-show={player.firstToShow || undefined}
          className={cn(
            "absolute -right-2 -top-2.5 z-10 rounded-md border px-1.5 py-0.5 text-[10px] font-extrabold leading-none tracking-wider shadow-lg",
            folded ? "border-slate-400/60 bg-slate-700 text-slate-100" : "border-sky-300/70 bg-sky-900 text-sky-50",
          )}
        >
          {folded ? "FOLD" : "先亮"}
        </div>
      )}

      {/* Position this hand. The button gets the white dealer-disc look; the blinds are blue. */}
      {position && (
        <div
          data-position={position}
          className={cn(
            "absolute -top-2.5 -left-2.5 z-10 flex h-6 min-w-6 items-center justify-center rounded-full border px-1.5 text-xs font-extrabold leading-none shadow-lg",
            position.startsWith("BTN")
              ? "border-amber-300 bg-gradient-to-b from-white to-slate-200 text-slate-900"
              : position === "SB" || position === "BB"
                ? "border-sky-300/70 bg-sky-700 text-white"
                : "border-white/25 bg-slate-800 text-slate-100",
          )}
          style={{ fontFamily: "var(--font-barlow-condensed), sans-serif" }}
        >
          {position}
        </div>
      )}

      {/*/!* Button badge *!/*/}
      {/*{isButton && (*/}
      {/*  <div className="absolute -top-2 left-1/2 -translate-x-1/2 bg-primary rounded-full px-2 py-0.5 text-[10px] font-bold text-primary-foreground border border-white/30 shadow-lg">*/}
      {/*    BTN*/}
      {/*  </div>*/}
      {/*)}*/}

      <div className="plate-details flex items-center gap-2">
        {/* Avatar */}
        <div className="plate-avatar relative h-10 w-10 shrink-0 rounded-full border-2 border-primary/70 bg-gradient-to-br from-primary/80 to-accent/60 overflow-hidden">
          <Avatar name={player.name} size={40} className="h-full w-full" />
        </div>

        {/* Player info */}
        <div className="flex-1 min-w-0">
          <p
            title={player.name}
            className="text-xs font-bold text-primary truncate"
            style={{
              textShadow: "0 0 8px rgba(212, 175, 55, 0.6), 0 1px 2px rgba(0, 0, 0, 0.8)",
              fontFamily: "var(--font-orbitron), sans-serif",
            }}
          >
            {player.name}
          </p>
          {player.points !== undefined && (
            <div className="plate-balance flex items-center gap-1 mt-0.5">
              <div className="relative w-3 h-3">
                <Image
                  src={chipsImg}
                  alt="Chips"
                  fill
                  className="object-contain"
                />
              </div>
              <span
                className="text-[10px] font-bold text-amber-300"
                style={{
                  textShadow: "0 0 6px rgba(251, 191, 36, 0.6), 0 1px 2px rgba(0, 0, 0, 0.8)",
                }}
              >
                {player.points.toLocaleString()}
              </span>
            </div>
          )}
          {status && (
            <span
              data-seat-status={player.readiness}
              className={cn("flex items-center gap-1 whitespace-nowrap text-xs font-bold leading-4", status.color)}
            >
              <span aria-hidden className="size-1.5 shrink-0 rounded-full bg-current" />
              {status.label}
            </span>
          )}
        </div>
      </div>
    </div>
  )
}

