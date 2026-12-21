"use client"

// 管理员在座位上直接加筹码:点「+」→ 选额度 → 再点一次确认。线下收了钱,线上两下就加上。
// 只有管理员看得到;服务器还会按账号再验一次。在这一手里的人,筹码等这手打完才上桌。

import { useEffect, useRef, useState } from "react"
import { cn } from "@/lib/utils"
import { adminAddChips } from "@/store/actions"
import { formatChips } from "@/utils/poker"

export default function AddChipsButton({
  nickname,
  presets,
  busted,
  inHand,
  pending,
  className = "-bottom-3 -right-3",
}: {
  /** 按钮挂在座位的哪个角(默认右下) */
  className?: string
  nickname: string
  /** 快捷额度,一般是 1 / 2 / 5 个买入 */
  presets: number[]
  /** 桌上没筹码了:按钮更醒目 */
  busted: boolean
  /** 正在这一手里:加的筹码这手打完才上桌 */
  inHand: boolean
  /** 已加、等这手打完才上桌的额度 */
  pending: number
}) {
  const [open, setOpen] = useState(false)
  const [pick, setPick] = useState<number | null>(null)
  const [custom, setCustom] = useState("")
  const box = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) {
        setOpen(false)
        setPick(null)
      }
    }
    document.addEventListener("mousedown", close)
    return () => document.removeEventListener("mousedown", close)
  }, [open])

  const confirm = (amount: number) => {
    adminAddChips(nickname, amount)
    setOpen(false)
    setPick(null)
    setCustom("")
  }
  const customN = Math.floor(Number(custom))

  return (
    <div ref={box} className={cn("absolute z-40", className)}>
      {pending > 0 && (
        <span
          title="这手打完就上桌"
          className="absolute -top-5 right-0 whitespace-nowrap rounded bg-emerald-700/90 px-1 text-[10px] font-bold text-white"
        >
          +{formatChips(pending)} 待上桌
        </span>
      )}
      <button
        type="button"
        data-add-chips={nickname}
        onClick={() => setOpen((v) => !v)}
        title={`给 ${nickname} 加筹码`}
        className={cn(
          "flex items-center justify-center rounded-full font-bold shadow-lg ring-1",
          busted
            ? "h-7 animate-pulse gap-1 bg-emerald-500 px-2.5 text-xs text-white ring-emerald-200"
            : "h-6 w-6 bg-black/85 text-sm text-emerald-300 ring-emerald-400/60 hover:bg-emerald-600 hover:text-white",
        )}
      >
        +{busted && <span>加筹码</span>}
      </button>
      {open && (
        <div className="absolute bottom-8 right-0 w-56 rounded-xl border border-emerald-400/50 bg-black/95 p-2.5 text-left shadow-2xl">
          <p className="mb-2 text-xs text-slate-300">
            给 <b className="text-white">{nickname}</b> 加筹码
            {inHand && <span className="block text-[10px] text-amber-300">他在这手里,打完这手才上桌</span>}
          </p>
          {pick === null ? (
            <>
              <div className="grid grid-cols-3 gap-1.5">
                {presets.map((a) => (
                  <button
                    key={a}
                    type="button"
                    data-add-preset={a}
                    onClick={() => setPick(a)}
                    className="num h-8 rounded-lg bg-emerald-600/80 text-sm font-bold text-white hover:bg-emerald-500"
                  >
                    +{formatChips(a)}
                  </button>
                ))}
              </div>
              <div className="mt-2 flex gap-1.5">
                <input
                  type="number"
                  min={1}
                  value={custom}
                  onChange={(e) => setCustom(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && customN > 0 && setPick(customN)}
                  placeholder="其他数额"
                  aria-label="加筹码数额"
                  className="num h-8 min-w-0 flex-1 rounded-lg border border-white/15 bg-white/5 px-2 text-sm text-white focus:border-emerald-400 focus:outline-none"
                />
                <button
                  type="button"
                  disabled={!(customN > 0)}
                  onClick={() => setPick(customN)}
                  className="h-8 rounded-lg bg-white/10 px-2.5 text-sm text-white disabled:opacity-40"
                >
                  加
                </button>
              </div>
            </>
          ) : (
            <div className="grid grid-cols-[1fr_auto] gap-1.5">
              <button
                type="button"
                data-add-confirm={pick}
                onClick={() => confirm(pick)}
                className="h-9 rounded-lg bg-emerald-500 text-sm font-bold text-white hover:brightness-110"
              >
                确认 +{formatChips(pick)}
              </button>
              <button
                type="button"
                onClick={() => setPick(null)}
                className="h-9 rounded-lg bg-white/10 px-2.5 text-sm text-slate-200"
              >
                改
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
