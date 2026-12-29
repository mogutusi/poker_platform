import type { BalanceMetric, BaseMetric, PublicStatsEntry, RatioMetric, StatsMetric } from "@/transport/rest"

export const BALANCES = {
  total_points: "总余额",
  points: "账户余额",
  table_points: "桌上筹码",
  credit_amount: "充值金额",
  credit_count: "充值次数",
} satisfies Record<BalanceMetric, string>

// 同一份清单供排序选择和行详情使用。只允许公开字段，避免误展示服务端以后添加的数据。
export const METRICS = {
  net: "净盈亏",
  most_won_from: "赢谁最多",
  most_lost_to: "输谁最多",
  hands: "手数",
  won_hands: "赢牌手数",
  seven_deuce_wins: "27 赢牌局数",
  win_rate: "胜率",
  bb_per_100: "每百手大盲 · bb/100",
  bb_hands: "有盲注记录手数",
  showdown_net: "摊牌盈亏",
  non_showdown_net: "非摊牌盈亏",
  avg_think_seconds: "平均思考时间",
  vpip: "主动入池 · VPIP",
  pfr: "翻牌前加注 · PFR",
  three_bet: "再加注 · 3-Bet",
  fold_to_three_bet: "遇再加注弃牌 · Fold to 3-Bet",
  cbet: "持续下注 · C-Bet",
  saw_flop: "看翻牌率",
  wtsd: "看翻牌后摊牌 · WTSD",
  wsd: "摊牌胜率 · W$SD",
  wwsf: "看翻牌后赢牌 · WWSF",
  af: "激进系数 · AF",
  aggressive: "翻牌后下注与加注",
  calls: "翻牌后跟注",
  emotes_per_hand: "每手表情数",
  emotes: "发送表情数",
} satisfies Record<BaseMetric, string>

export const RIVAL_METRICS = ["most_won_from", "most_lost_to"] as const

export const GROUPS: { title: string; keys: BaseMetric[] }[] = [
  { title: "牌局成绩", keys: [
    "net", ...RIVAL_METRICS, "hands", "won_hands", "seven_deuce_wins", "win_rate", "bb_per_100", "bb_hands",
    "showdown_net", "non_showdown_net", "avg_think_seconds",
  ] },
  { title: "翻牌前", keys: ["vpip", "pfr", "three_bet", "fold_to_three_bet"] },
  { title: "翻牌后", keys: ["cbet", "saw_flop", "wtsd", "wsd", "wwsf", "af", "aggressive", "calls"] },
  { title: "表情包", keys: ["emotes_per_hand", "emotes"] },
]

const ratios = new Set<BaseMetric>(["vpip", "pfr", "three_bet", "fold_to_three_bet", "cbet", "saw_flop", "wtsd", "wsd", "wwsf"] satisfies RatioMetric[])
export const RATIO_OPTIONS = { pct: "比率", made: "达成次数", chances: "机会数" }
export type RatioView = keyof typeof RATIO_OPTIONS

export function isRatio(key: BaseMetric): key is RatioMetric {
  return ratios.has(key)
}

export function sortMetric(key: BaseMetric, mode: RatioView): StatsMetric {
  return mode !== "pct" && isRatio(key) ? `${key}_${mode}` : key
}

const pct = new Intl.NumberFormat("zh-CN", { style: "percent", maximumFractionDigits: 1 })
const decimal = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 3 })
const signed = new Intl.NumberFormat("zh-CN", { signDisplay: "exceptZero", maximumFractionDigits: 2 })

function formatAverage(value: number | null, unit = "") {
  if (value == null) return "—"
  return (value > 0 && value < 0.001 ? "<0.001" : decimal.format(value)) + unit
}

export function displayMetric(entry: PublicStatsEntry, metric: BaseMetric, mode: RatioView = "pct"): { text: string; sample?: string; color?: string } {
  const s = entry.summary
  switch (metric) {
    case "most_won_from":
    case "most_lost_to": {
      const rival = entry[metric]
      if (!rival) return { text: "—" }
      const won = metric === "most_won_from"
      return {
        text: signed.format(won ? rival.amount : -rival.amount),
        sample: rival.nickname,
        color: won ? "text-emerald-300" : "text-rose-300",
      }
    }
    case "net":
    case "showdown_net":
    case "non_showdown_net":
    case "bb_per_100": {
      const v = s[metric]
      return {
        text: v === null ? "—" : signed.format(v),
        sample: metric === "bb_per_100" ? `${entry.bb_hands} 手有盲注记录` : undefined,
        color: !v ? undefined : v > 0 ? "text-emerald-300" : "text-rose-300",
      }
    }
    case "hands":
    case "won_hands":
      return { text: decimal.format(s[metric]) }
    case "seven_deuce_wins":
      return { text: entry.seven_deuce_wins == null ? "—" : `${decimal.format(entry.seven_deuce_wins)} 手` }
    case "win_rate":
      return { text: s.win_rate === null ? "—" : pct.format(s.win_rate), sample: `${s.won_hands} / ${s.hands}` }
    case "af":
      return { text: s.af === null ? "—" : decimal.format(s.af), sample: `${entry.aggressive} / ${entry.calls}` }
    case "bb_hands":
    case "aggressive":
    case "calls":
      return { text: decimal.format(entry[metric]) }
    case "emotes":
      return { text: entry.emote_hands ? decimal.format(entry.emotes) : "—" }
    case "avg_think_seconds":
      return {
        text: formatAverage(entry.avg_think_seconds, " 秒"),
        sample: `已计时 ${decimal.format(entry.think_samples)} 次操作`,
      }
    case "emotes_per_hand":
      return {
        text: formatAverage(entry.emotes_per_hand),
        sample: entry.emote_hands ? `共发送 ${decimal.format(entry.emotes)} 次` : undefined,
      }
    default: {
      const r = s[metric]
      const rate = r.pct === null ? "—" : pct.format(r.pct)
      if (mode === "made") return { text: r.chances ? decimal.format(r.made) : "—", sample: `${r.chances} 次机会 · ${rate}` }
      if (mode === "chances") return { text: decimal.format(r.chances), sample: `达成 ${r.made} 次 · ${rate}` }
      return { text: rate, sample: `${r.made} / ${r.chances}` }
    }
  }
}

// 荣誉只比较本次返回的这批玩家。无样本、全零不给奖，并列不按昵称硬选一人。
export function leaders(rows: PublicStatsEntry[], key: "hands" | "emotes_per_hand") {
  const score = (row: PublicStatsEntry) => key === "hands" ? row.summary.hands : row.emotes_per_hand ?? 0
  const best = rows.reduce((max, row) => Math.max(max, score(row)), 0)
  return best > 0 ? rows.filter(row => score(row) === best) : []
}

// 不依赖浏览器时区。月份边界和当前月均与服务端的北京时间约定一致。
export const MIN_MONTH = "1970-01"
export function shiftMonth(month: string, delta: -1 | 1) {
  const [y, m] = month.split("-").map(Number)
  return new Date(Date.UTC(y, m - 1 + delta, 1)).toISOString().slice(0, 7)
}
