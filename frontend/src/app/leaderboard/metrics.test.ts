import { expect, it } from "vitest"
import type { PublicStatsEntry } from "@/transport/rest"
import { BALANCES, displayMetric, GROUPS, isRatio, leaders, METRICS, shiftMonth, sortMetric } from "./metrics"

const ratio = { made: 1, chances: 4, pct: 0.25 }
const row: PublicStatsEntry = {
  nickname: "alice", rank: 1, bb_hands: 17, calls: 2, aggressive: 3,
  avg_think_seconds: 2.345, think_samples: 38, seven_deuce_wins: 2,
  emotes: 9, emote_hands: 12, emotes_per_hand: 0.75,
  summary: {
    hands: 20, net: 500, bb_per_100: 1.23, won_hands: 8, win_rate: 0.4,
    vpip: ratio, pfr: ratio, three_bet: ratio, fold_to_three_bet: ratio, cbet: ratio,
    saw_flop: ratio, wtsd: ratio, wsd: ratio, wwsf: ratio, af: 1.5,
    showdown_net: 520, non_showdown_net: -20,
  },
}

it("公开指标清单覆盖全部排序键且详情无重复，独立于手牌历史", () => {
  const keys = GROUPS.flatMap(g => g.keys)
  expect(keys).toHaveLength(26)
  expect(keys).not.toContain("emote_hands")
  expect(keys.toSorted()).toEqual(Object.keys(METRICS).sort())
  expect(Object.keys(BALANCES)).toHaveLength(5)
  const withPrivateData = { ...row, combos: ["AKs"], hole_cards: ["As", "Ks"] }
  for (const key of keys) {
    const display = displayMetric(withPrivateData, key)
    expect(display.text).not.toMatch(/NaN|undefined|AKs|As|Ks/)
  }
})

it("对手净输赢按金额排序，显示昵称及方向，兼容无对手和旧版缺少字段", () => {
  const withRivals = {
    ...row,
    most_won_from: { nickname: "小明", amount: 2300 },
    most_lost_to: { nickname: "bob", amount: 1800 },
  }
  expect(displayMetric(withRivals, "most_won_from")).toEqual({ text: "+2,300", sample: "小明", color: "text-emerald-300" })
  expect(displayMetric(withRivals, "most_lost_to")).toEqual({ text: "-1,800", sample: "bob", color: "text-rose-300" })
  for (const key of ["most_won_from", "most_lost_to"] as const) {
    expect(sortMetric(key, "pct")).toBe(key)
    expect(isRatio(key)).toBe(false)
    expect(displayMetric(row, key)).toEqual({ text: "—" })
    expect(displayMetric({ ...row, [key]: null }, key)).toEqual({ text: "—" })
  }
})

it("比率、每百手大盲和激进系数展示样本量，表情频率只附发送总数", () => {
  expect(displayMetric(row, "win_rate")).toEqual({ text: "40%", sample: "8 / 20" })
  expect(displayMetric(row, "vpip")).toEqual({ text: "25%", sample: "1 / 4" })
  expect(displayMetric(row, "af")).toEqual({ text: "1.5", sample: "3 / 2" })
  expect(displayMetric(row, "bb_per_100").sample).toContain("17")
  expect(displayMetric(row, "emotes_per_hand")).toEqual({ text: "0.75", sample: "共发送 9 次" })
  expect(displayMetric(row, "emotes")).toEqual({ text: "9" })
  expect(displayMetric({ ...row, summary: { ...row.summary, af: null }, calls: 0 }, "af").text).toBe("—")
})

it("27 赢牌局数按触发规则的手数显示，区分零次和缺少记录", () => {
  const key = "seven_deuce_wins"
  expect(sortMetric(key, "pct")).toBe(key)
  expect(isRatio(key)).toBe(false)
  expect(displayMetric(row, key)).toEqual({ text: "2 手" })
  expect(displayMetric({ ...row, seven_deuce_wins: 0 }, key).text).toBe("0 手")
  expect(displayMetric({ ...row, seven_deuce_wins: null }, key).text).toBe("—")
})

it("思考时间按秒排序，样本按操作次数展示，区分零秒和没有计时记录", () => {
  const key = "avg_think_seconds"
  expect(sortMetric(key, "pct")).toBe(key)
  expect(sortMetric(key, "chances")).toBe(key)
  expect(METRICS).not.toHaveProperty("think_samples")
  expect(displayMetric(row, key)).toEqual({ text: "2.345 秒", sample: "已计时 38 次操作" })
  expect(displayMetric({ ...row, avg_think_seconds: 0 }, key).text).toBe("0 秒")
  expect(displayMetric({ ...row, avg_think_seconds: 0.0004 }, key).text).toBe("<0.001 秒")
  expect(displayMetric({ ...row, avg_think_seconds: null, think_samples: 0 }, key))
    .toEqual({ text: "—", sample: "已计时 0 次操作" })
})

it("不把采集前的表情当成零，零或无样本不评表情王，正数并列全部保留", () => {
  const missing = { ...row, emotes: 0, emote_hands: 0, emotes_per_hand: null }
  const none = { ...row, emotes: 0, emotes_per_hand: 0 }
  const tied = { ...row, nickname: "bob", emotes: 3, emote_hands: 4 }
  expect(displayMetric(missing, "emotes").text).toBe("—")
  expect(displayMetric(missing, "emotes_per_hand").sample).toBeUndefined()
  expect(displayMetric(none, "emotes").text).toBe("0")
  expect(leaders([missing, none], "emotes_per_hand")).toEqual([])
  expect(leaders([none, tied, row], "emotes_per_hand")).toEqual([tied, row])
  expect(leaders([], "hands")).toEqual([])
})

it("9 个比率能分别按比率、次数、机会排序，零次机会与没有达成样本不同", () => {
  const keys = GROUPS.flatMap(g => g.keys)
  const ratios = keys.filter(isRatio)
  expect(ratios).toHaveLength(9)
  const options = keys.flatMap(key => [sortMetric(key, "pct"), sortMetric(key, "made"), sortMetric(key, "chances")])
  expect(new Set(options).size).toBe(44)
  for (const key of ratios) {
    expect(sortMetric(key, "made")).toBe(key + "_made")
    expect(sortMetric(key, "chances")).toBe(key + "_chances")
    const noData = { ...row, summary: { ...row.summary, [key]: { made: 0, chances: 0, pct: null } } }
    expect(displayMetric(noData, key).text).toBe("—")
    expect(displayMetric(noData, key, "made").text).toBe("—")
    expect(displayMetric(noData, key, "chances").text).toBe("0")
    expect(displayMetric(row, key, "made").text).toBe("1")
  }
  expect(displayMetric(row, "bb_hands").text).toBe("17")
})

it("自然月沿日历跨年移动，不按固定天数近似", () => {
  expect(shiftMonth("2026-01", -1)).toBe("2025-12")
  expect(shiftMonth("2025-12", 1)).toBe("2026-01")
  expect(shiftMonth("2024-03", -1)).toBe("2024-02")
})
