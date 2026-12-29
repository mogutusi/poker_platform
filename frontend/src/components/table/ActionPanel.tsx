"use client"

// The bottom-right action panel: bet sizing on top, the three big decisions below.
//
// Legality stays with the server (docs/architecture.md, frontend invariant 1): the server still
// judges every action and answers with an error pill if it disagrees. What this panel does is grey
// out the choices that obviously aren't there, from the numbers the server already sent:
//   - nothing to call → no Fold / Call (Fold would be rejected: check is free)
//   - something to call → no Check
//   - can't make a full raise → no Raise / sizing (an all-in for more is still allowed)
//   - nobody else left who can act (everyone else all-in) → only Call or Fold
// The sizing presets are only *suggestions* for the amount box (the default is 3x the bet you
// face); the floor is the server's min_raise_to and nothing here re-derives it.

import { useEffect, useState } from "react"
import { cn } from "@/lib/utils"
import { ALLIN_CLASS, levelClass, levelName } from "./betLevel"

interface ActionPanelProps {
  myTurn: boolean
  /** Changes when a new turn starts; resets the amount box to the server's floor. */
  turnKey: string
  actingName: string | null
  callAmount: number
  minRaiseTo: number
  pot: number
  lastBet: number
  /** Your remaining stack and what you've already put in this street. */
  stack: number
  myBet: number
  bigBlind: number
  /** What a raise now would make it on this street (2 = raise, 3 = 3-bet, …); colours the button. */
  raiseLevel: number
  /** Someone besides you can still act (not folded, not all-in). If not, raising is pointless. */
  othersCanAct: boolean
  onFold: () => void
  onCheck: () => void
  onCall: () => void
  onRaise: (to: number) => void
  onAllIn: () => void
}

export default function ActionPanel(p: ActionPanelProps) {
  // null = use the default size below (recomputed as the server's numbers change).
  const [amount, setAmount] = useState<number | "" | null>(null)
  useEffect(() => setAmount(null), [p.turnKey])

  const maxTo = p.stack + p.myBet
  const floor = Math.min(p.minRaiseTo, maxTo)
  const clamp = (v: number) => Math.max(floor, Math.min(maxTo, Math.round(v)))

  // Pot-fraction raise-to: call first, then raise by a fraction of the pot after calling.
  const potAfterCall = p.pot + p.callAmount
  // Default size (no button for it, it's just what the box starts at): raise to 3x the bet you're facing (preflop that's 3 big blinds; facing a raise to
  // 6 it's 18). With no bet to face, open for half the pot. Never below the server's floor
  // (min_raise_to) and never more than your stack - the server still judges the amount.
  const threeX = clamp(p.lastBet * 3)
  const defaultTo = p.lastBet > 0 ? threeX : clamp(Math.max(p.bigBlind, potAfterCall / 2))
  const raiseTo = amount ?? defaultTo
  const validRaise = raiseTo !== "" && Number.isSafeInteger(raiseTo) && raiseTo >= p.minRaiseTo && raiseTo <= maxTo
  // Pot-fraction sizes: 33% / 50% / 75% / 100% / 150% of the pot after calling.
  const frac = (f: number) => clamp(p.lastBet + potAfterCall * f)
  const presets: { label: string; to: number }[] = [
    { label: "Min", to: p.minRaiseTo }, // the server's minimum legal raise
    { label: "33%", to: frac(1 / 3) },
    { label: "50%", to: frac(1 / 2) },
    { label: "75%", to: frac(3 / 4) },
    { label: "100%", to: frac(1) },
    { label: "150%", to: frac(1.5) },
  ]

  const disabled = !p.myTurn
  const facing = p.callAmount > 0
  const callFor = Math.min(p.callAmount, p.stack) // short stack: calling puts you all-in for less
  const canCheck = !facing
  const canFold = facing
  const canCall = facing && p.stack > 0
  const canRaise = p.othersCanAct && maxTo >= p.minRaiseTo // a full raise fits in your stack
  const canShove = p.othersCanAct && maxTo > p.lastBet // all-in puts in more than a call
  const bigBtn =
    "min-w-0 flex-1 rounded-xl font-condensed text-lg font-semibold tracking-wide text-white shadow-[0_10px_20px_-10px_rgba(0,0,0,0.9)] transition-[filter,transform] active:translate-y-px disabled:cursor-not-allowed disabled:opacity-35 enabled:hover:brightness-110 md:text-xl"
  /** On your turn, a choice that isn't available is solid grey (not just dimmed like when it's not your turn). */
  const off = (available: boolean) =>
    p.myTurn && !available ? "bg-none! bg-slate-700! text-slate-400! ring-0! shadow-none! opacity-60!" : ""

  return (
    // Portrait stacks sizing over decisions. Landscape keeps the two groups side by side.
    <div className="flex w-[780px] min-w-0 max-w-full flex-col gap-1">
      {/* Who's on the clock. When it isn't you the buttons are dim, so say who we're waiting for. */}
      <p className={cn("truncate text-center text-xs leading-4", p.myTurn ? "font-semibold text-gold" : "text-muted-ink")}>
        {p.myTurn ? "轮到你行动" : `等待 ${p.actingName ?? "…"} 行动`}
      </p>

      <div className="flex flex-col items-stretch gap-1.5 min-[560px]:flex-row md:gap-2">
      <div className="panel flex min-w-0 flex-col gap-1 p-1.5 min-[560px]:flex-1 md:gap-1.5 md:p-2">
        <div className="grid grid-cols-[repeat(6,minmax(0,1fr))_minmax(52px,1.7fr)] items-center gap-1 md:gap-1.5">
          {presets.map((pr) => (
            <button
              key={pr.label}
              type="button"
              disabled={disabled || !canRaise}
              onClick={() => setAmount(pr.to)}
              className={cn(
                "h-8 min-w-0 rounded-md border font-condensed text-xs font-semibold transition-colors disabled:opacity-35 sm:text-sm lg:h-7",
                raiseTo === pr.to && canRaise
                  ? "border-raise/70 bg-raise/15 text-raise"
                  : "border-line bg-panel-raised text-ink enabled:hover:border-raise/50",
              )}
            >
              {pr.label}
            </button>
          ))}
          <input
            type="number"
            inputMode="numeric"
            aria-label="加注到"
            aria-invalid={canRaise && !validRaise}
            min={p.minRaiseTo}
            max={maxTo}
            value={raiseTo}
            disabled={disabled || !canRaise}
            onChange={(e) => setAmount(e.target.value === "" ? "" : Number(e.target.value))}
            className="num h-8 w-full min-w-0 rounded-md border border-line bg-room px-1 text-right text-base font-semibold text-ink focus:border-raise focus:outline-none disabled:opacity-35 aria-invalid:border-fold lg:h-7 lg:px-2"
          />
        </div>
        <div className="flex items-center gap-1.5">
          <input
            type="range"
            aria-label="加注滑杆"
            min={floor}
            max={Math.max(floor, maxTo)}
            step={Math.max(1, p.bigBlind / 2)}
            value={raiseTo === "" ? floor : Math.min(Math.max(raiseTo, floor), maxTo)}
            disabled={disabled || !canRaise || maxTo <= floor}
            onChange={(e) => setAmount(Number(e.target.value))}
            className="h-8 min-w-0 flex-1 cursor-pointer accent-[#f09a2e] disabled:opacity-35 lg:h-2"
          />
          <button
            type="button"
            aria-label="Raise"
            disabled={disabled || !canRaise || !validRaise}
            onClick={() => { if (validRaise) p.onRaise(raiseTo) }}
            className={cn(bigBtn, "h-10 flex-none basis-[46%] text-base leading-tight md:basis-[170px] md:text-base lg:h-9", levelClass(p.lastBet === 0 ? 1 : p.raiseLevel), off(canRaise))}
          >
            {p.lastBet === 0 ? "Bet" : `${levelName(p.raiseLevel)} to`} <span className="num">{validRaise ? raiseTo.toLocaleString() : "—"}</span>
          </button>
          <button
            type="button"
            disabled={disabled || !canShove}
            onClick={p.onAllIn}
            className={cn(bigBtn, "h-10 flex-none whitespace-nowrap px-2 text-base md:px-4 md:text-base lg:h-9", ALLIN_CLASS, off(canShove))}
          >
            All-in
          </button>
        </div>
      </div>

      <div className="flex min-h-11 shrink-0 gap-1.5 min-[560px]:w-[42%] md:w-[46%] md:gap-2 lg:w-[370px]">
        <button type="button" disabled={disabled || !canFold} onClick={p.onFold} className={cn(bigBtn, "h-auto bg-fold", off(canFold))}>
          Fold
        </button>
        <button
          type="button"
          disabled={disabled || !canCheck}
          onClick={p.onCheck}
          className={cn(bigBtn, "h-auto bg-[oklch(0.4_0.05_50)]", off(canCheck))}
        >
          Check
        </button>
        <button
          type="button"
          disabled={disabled || !canCall}
          onClick={p.onCall}
          className={cn(bigBtn, "h-auto flex-col gap-0 bg-call leading-tight [overflow-wrap:anywhere] max-md:flex-[1.4]", off(canCall))}
        >
          <span>
            Call <span className="num">{callFor.toLocaleString()}</span>
          </span>
          {canCall && callFor < p.callAmount && <span className="text-[11px] font-bold tracking-wider text-white/85">ALL-IN</span>}
        </button>
      </div>
      </div>
    </div>
  )
}
