import { expect, it } from "vitest"
import { emptyHudSnapshot, formatVsMe } from "./TablePlayerCard"

it("我对 TA 净输赢格式化区分净赢、净输与平手/无记录", () => {
  expect(formatVsMe(2450)).toEqual({ text: "+2,450", cls: "text-emerald-300" })
  expect(formatVsMe(-1200)).toEqual({ text: "-1,200", cls: "text-rose-300" })
  expect(formatVsMe(0)).toEqual({ text: "0", cls: "text-muted-ink" })
  expect(formatVsMe(null)).toEqual({ text: "0", cls: "text-muted-ink" })
  expect(formatVsMe(undefined)).toEqual({ text: "0", cls: "text-muted-ink" })
})

it("空牌桌玩家公开快照初始化三组独立映射", () => {
  const snap = emptyHudSnapshot()
  expect(snap.stats.size).toBe(0)
  expect(snap.balances.size).toBe(0)
  expect(snap.emotes.size).toBe(0)
})
