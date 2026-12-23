"use client"

// 音量(0125):点喇叭打开一个小面板——音量滑杆 + 静音。音量和静音各自记在这个浏览器里。
// 拖滑杆时会放一下过牌声当试听。

import { useEffect, useRef, useState } from "react"
import { playCheck, setSoundEnabled, setSoundVolume, soundEnabled, soundVolume } from "@/utils/sound"

export default function SoundControl() {
  const [open, setOpen] = useState(false)
  const [on, setOn] = useState(true)
  const [vol, setVol] = useState(80)
  const box = useRef<HTMLDivElement>(null)
  const preview = useRef(0)
  useEffect(() => {
    setOn(soundEnabled())
    setVol(Math.round(soundVolume() * 100))
  }, [])
  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener("mousedown", close)
    return () => document.removeEventListener("mousedown", close)
  }, [open])

  const muted = !on || vol === 0
  const icon = muted ? "🔇" : vol < 40 ? "🔈" : vol < 75 ? "🔉" : "🔊"
  const change = (v: number) => {
    setVol(v)
    setSoundVolume(v / 100)
    if (v > 0 && !on) {
      setOn(true)
      setSoundEnabled(true)
    }
    const now = Date.now()
    if (now - preview.current > 250) {
      preview.current = now
      playCheck() // 试听
    }
  }

  return (
    <div ref={box} className="relative">
      <button
        type="button"
        data-testid="sound-button"
        onClick={() => setOpen((v) => !v)}
        aria-label="音量"
        title={muted ? "音效:关" : `音量 ${vol}%`}
        className="flex h-8 w-8 items-center justify-center rounded-lg border border-line bg-panel text-base hover:border-muted-ink"
      >
        {icon}
      </button>
      {open && (
        <div className="absolute right-0 top-10 z-50 w-56 rounded-xl border border-line bg-black/95 p-3 shadow-2xl">
          <div className="mb-2 flex items-center justify-between text-xs text-slate-300">
            <span>音量</span>
            <span className="num font-semibold text-white">{muted ? "静音" : `${vol}%`}</span>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              data-testid="sound-mute"
              onClick={() => {
                setOn(!on)
                setSoundEnabled(!on)
              }}
              aria-label={on ? "静音" : "取消静音"}
              className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-white/15 text-sm hover:bg-white/10"
            >
              {on ? "🔊" : "🔇"}
            </button>
            <input
              type="range"
              min={0}
              max={100}
              step={5}
              value={vol}
              onChange={(e) => change(Number(e.target.value))}
              aria-label="音量大小"
              data-testid="sound-volume"
              className="h-1.5 w-full cursor-pointer accent-[var(--color-gold,#e2b84b)]"
            />
          </div>
        </div>
      )}
    </div>
  )
}
