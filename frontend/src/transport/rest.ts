// REST:**每一个端点都走加密信封**,登录是唯一暴露在外的入口(见 docs/transport.md §五 /
// service/docs/auth.md §加密信道)。0094 之前 lobby/leaderboard/hands 是明文 GET,那是 P5 落地前的
// 残留——没有 TLS 的前提下,明文读等于把房间、排行、逐手财务流水裸露在内网上。
// 牌局操作一律走 ws,不在这里。

import type { RoomStatus } from '@/types/wire.gen'
import { openRestResponse, restRequest } from './envelopes'
import { mediaFrame } from './mediaWorker'
import { API_BASE_URL } from './config'
import { getSession, nextRestSeq, requireSession } from './session'
import type { Withdrawal } from './wallet'

// ── 读接口(同样走信封,需已登录)──

/** 大厅桌面预览的一个已占座位(公开信息:谁坐哪、桌上多少筹码)。 */
export interface LobbySeat {
  seat_position: number
  nickname: string
  points: number
}

/** 大厅房间列表:汇总信息 + 已占座位(预览用)。底牌、行动等牌局细节要 join_room 之后由 StateSnapshot 带来。 */
export interface RoomMeta {
  id: string
  small_blind: number
  big_blind: number
  buy_in: number
  max_seats: number
  seated: number
  watching: number
  status: RoomStatus  // 取 codegen 产物,不手抄字面量:抄一份就是第二处会漂的协议事实源(0099)
  seats: LobbySeat[]
}

export type RankOrder = 'asc' | 'desc'
export type BalanceMetric = 'points' | 'table_points' | 'total_points' | 'credit_amount' | 'credit_count'

export interface LeaderboardEntry {
  rank: number
  nickname: string
  points: number
  table_points: number
  total_points: number
  credit_amount: number
  credit_count: number
}

export type BoardPeriod = { period: 'month'; month?: string } | { period: 'all' }
type BoardLength = { full: true; limit?: never } | { limit?: number; full?: never }

interface BoardRange {
  period: 'month' | 'all'
  month: string | null
  current_month: string
}

export interface BalanceLeaderboard extends BoardRange {
  metric: BalanceMetric
  truncated: boolean
  order: RankOrder
  entries: LeaderboardEntry[]
  /** 全服余额合计，不受查询条数限制。 */
  total_points: number
}

export interface PublicCredits extends BoardRange {
  entries: {
    id: number
    nickname: string
    amount: number
    kind: 'initial_credit' | 'grant' | 'direct_grant'
    created_at: string
  }[]
  next_before: number | null
}

/**
 * 一手已结束牌局的历史条目(service/app/rest/hands.py `HandRecordView`)。
 * 底牌只给你自己的,和摊牌时亮出来的;别人没亮的牌服务器不会发(见 service/docs/rest.md)。
 */
export interface HandRecord {
  /** 自增主键,兼作下一页游标(下一页传 before=本页最后一条的 id)。 */
  id: number
  /** 手牌标识,形如 `"房名:序号"`;房名要用 handRoom() 取,别自己 split。 */
  dedupe_key: string
  /** ISO 时间串,由后端墙钟盖。 */
  start_time: string
  end_time: string
  /** 各子池之和,不含退还的未叫注。 */
  final_pot: number
  /** 该手全部参与者,按昵称升序;net = final_points - initial_points。 */
  participants: HandParticipant[]
  /** 公共牌,如 ["Ah","7c","2d"];翻牌前结束为空。较早(没记明细)的手也为空。 */
  board: string[]
  /** 发两次时的第二组完整公共牌，含两组共用的牌。单次为空数组，旧响应可缺省。 */
  second_board?: string[]
  /** 庄位座位号(0 起);较早的手为 null。 */
  button_position: number | null
  big_blind: number | null
}

export interface HandParticipant {
  nickname: string
  initial_points: number
  final_points: number
  net: number
  /** 座位号(0 起);较早的手为 null。 */
  seat_position: number | null
  /** 底牌,如 ["As","Kd"]:只有自己的,或摊牌亮过的才有,其余为 null。 */
  /** 只亮了一张的话,没亮的那张是 null(0116)。 */
  hole_cards: (string | null)[] | null
  /** 摊牌时亮了牌。 */
  showed: boolean
}

export interface HandsQuery {
  /** 按参与者昵称过滤;此人没打过任何一手(或根本不存在)时返回空数组。 */
  user?: string
  /** 按房名精确过滤。 */
  room?: string
  /** 游标:只取 id 严格小于它的记录,即「更旧的一页」。 */
  before?: number
  limit?: number
}

/** 去掉值为 undefined 的键:信封内层是 JSON,`{"limit": undefined}` 序列化后那个键会消失,但显式列出更清楚。 */
type QueryValue = string | number | boolean
function defined(params: Record<string, QueryValue | undefined>): Record<string, QueryValue> {
  return Object.fromEntries(Object.entries(params).filter(([, v]) => v !== undefined)) as Record<string, QueryValue>
}

export async function fetchRooms(): Promise<RoomMeta[]> {
  return (await postSealed<{ rooms: RoomMeta[] }>('/lobby/rooms', {})).rooms
}

function boardPeriod(q: BoardPeriod) {
  return { period: q.period, month: q.period === 'month' ? q.month : undefined }
}

export function fetchLeaderboard(
  q: BoardPeriod & BoardLength & { metric?: BalanceMetric; order?: RankOrder } = { period: 'all' },
): Promise<BalanceLeaderboard> {
  return postSealed('/leaderboard', defined({ ...boardPeriod(q), metric: q.metric, order: q.order, limit: q.limit, full: q.full }))
}

/** 已入账的公开发放记录，独立于管理员的审批、备注及审计账本。 */
export function fetchLeaderboardCredits(q: BoardPeriod & { before?: number; limit?: number } = { period: 'all' }): Promise<PublicCredits> {
  return postSealed('/leaderboard/credits', defined({ ...boardPeriod(q), before: q.before, limit: q.limit }))
}

/** 一个比率:做了几次 / 有几次机会;没机会时 pct 为 null。 */
export interface Ratio {
  made: number
  chances: number
  pct: number | null
}

/** POST /stats/me(service/app/rest/stats.py `PlayerStats`)。只有自己的数据。 */
export interface PlayerStats {
  nickname: string
  summary: {
    hands: number
    net: number
    bb_per_100: number | null
    won_hands: number
    win_rate: number | null
    vpip: Ratio
    pfr: Ratio
    three_bet: Ratio
    fold_to_three_bet: Ratio
    cbet: Ratio
    saw_flop: Ratio
    wtsd: Ratio
    wsd: Ratio
    wwsf: Ratio
    af: number | null
    showdown_net: number
    non_showdown_net: number
  }
  positions: { position: string; hands: number; net: number; bb_per_100: number | null; vpip: number | null }[]
  /** 打过的起手牌格子,如 "AKs" / "AKo" / "AA"。没打过的不在里面。 */
  combos: { combo: string; hands: number; net: number; won: number; vpip: number; vpip_chances?: number }[]
  /** 累计盈亏曲线:总 / 摊牌 / 非摊牌。 */
  graph: { n: number; net: number; sd: number; nsd: number }[]
  /** 最近的手,新→旧(最多 300)。 */
  recent: {
    id: number
    end_time: string
    hole_cards: string[] | null
    board: string[]
    second_board?: string[]
    net: number
    pot: number
    combo: string | null
    position: string | null
    showed: boolean
  }[]
}

// 排行榜仅使用公开的动作与结算汇总。个人接口中的底牌、组合、位置和逐手记录不属于排行榜。
export type BaseMetric = keyof PlayerStats['summary'] | 'bb_hands' | 'aggressive' | 'calls' | 'avg_think_seconds' | 'seven_deuce_wins'
  | 'emotes' | 'emotes_per_hand' | 'most_won_from' | 'most_lost_to'
export type RatioMetric = {
  [K in keyof PlayerStats['summary']]: PlayerStats['summary'][K] extends Ratio ? K : never
}[keyof PlayerStats['summary']]
export type StatsMetric = BaseMetric | `${RatioMetric}_${'made' | 'chances'}`

export const BOARD_POSITIONS = ['BTN', 'BTN/SB', 'SB', 'BB', 'UTG', 'UTG+1', 'UTG+2', 'LJ', 'HJ', 'CO'] as const
export type BoardPosition = typeof BOARD_POSITIONS[number]

/** 两人净输赢估值，正数表示金额大小，方向由字段名确定。 */
interface Rival {
  nickname: string
  amount: number
}

export interface PublicStatsEntry {
  rank: number | null
  nickname: string
  summary: PlayerStats['summary']
  bb_hands: number
  aggressive: number
  calls: number
  seven_deuce_wins: number | null
  avg_think_seconds: number | null
  think_samples: number
  emotes: number
  emote_hands: number
  emotes_per_hand: number | null
  most_won_from?: Rival | null
  most_lost_to?: Rival | null
}

export interface PublicLeaderboard extends BoardRange {
  position: BoardPosition | null
  truncated: boolean
  metric: StatsMetric
  order: RankOrder
  entries: PublicStatsEntry[]
}

export type LeaderboardQuery = BoardPeriod & BoardLength & {
  position?: BoardPosition
  metric?: StatsMetric
  order?: RankOrder
}

type ReportProgress = (percent: number) => boolean

export function fetchLeaderboardStats(q: LeaderboardQuery, progress?: ReportProgress): Promise<PublicLeaderboard> {
  return fetchStats<PublicLeaderboard>('/leaderboard/stats', defined({
    ...boardPeriod(q), position: q.position,
    metric: q.metric, order: q.order, limit: q.limit, full: q.full,
  }), progress)
}

export interface EmoteUsageEntry {
  emote: string
  count: number
}

interface EmoteUsage extends BoardRange {
  position: BoardPosition | null
  entries: EmoteUsageEntry[]
}

export function fetchEmoteUsage(
  q: BoardPeriod & { position?: BoardPosition; nickname?: string }, progress?: ReportProgress,
): Promise<EmoteUsage> {
  return fetchStats<EmoteUsage>('/leaderboard/stats', defined({
    ...boardPeriod(q), position: q.position, emote_usage: true, nickname: q.nickname,
  }), progress)
}

/** 身份由服务器按会话确定。首次请求及回填进度轮询都只发送时间范围和进度选项。 */
export function fetchMyStats(q: { since?: number } = {}, progress?: ReportProgress): Promise<PlayerStats> {
  return fetchStats<PlayerStats>('/stats/me', defined({ since: q.since }), progress)
}

async function fetchStats<T extends object>(
  path: '/stats/me' | '/leaderboard/stats', params: object, progress?: ReportProgress,
): Promise<T> {
  if (!progress) return postSealed<T>(path, params)
  const session = requireSession()
  for (;;) {
    const response = await postSealed<T | { backfill_percent: number }>(path, { ...params, report_progress: true })
    if (!('backfill_percent' in response)) return response
    if (!progress(response.backfill_percent)) throw new Error('statistics view changed')
    await new Promise(resolve => setTimeout(resolve, 1500))
    if (getSession() !== session || !progress(response.backfill_percent)) throw new Error('statistics view changed')
  }
}

/**
 * 手牌历史,新→旧。走信封,需已登录。
 *
 * 分页用游标不用 offset:传 `before=上一页最后一条的 id` 取下一页。返回条数少于 limit 就是到底了。
 */
export async function fetchHands(q: HandsQuery = {}): Promise<HandRecord[]> {
  const params = defined({ user: q.user, room: q.room, before: q.before, limit: q.limit })
  return (await postSealed<{ hands: HandRecord[] }>('/hands', params)).hands
}

/**
 * 从 dedupe_key 取房名。
 *
 * 后端的 HandRecordView **不带独立的 room 字段**(房名只在 dedupe_key 里),所以要展示房名得在这儿还原。
 * 按最后一个冒号切:房名是用户可起的动态名,自己可能含冒号,从左边切会截断。
 */
export function handRoom(record: HandRecord): string {
  const i = record.dedupe_key.lastIndexOf(':')
  return i < 0 ? record.dedupe_key : record.dedupe_key.slice(0, i)
}

// ── 需身份的端点(加密信封)──

/**
 * 发一个加密信封请求。响应回显请求的 seq,服务器用滑动窗判重。
 *
 * 重试必须重新调用本函数(会拿到新 seq);把同一个 frame 原样重发一定被判成重放。
 */
export async function postSealed<T>(path: string, payload: unknown): Promise<T> {
  const session = requireSession()
  const seq = nextRestSeq()
  const request = path === '/media/upload'
    ? await mediaFrame(session, seq, path, payload)
    : restRequest(session.rest, session.sessionId, seq, path, payload).body
  if (getSession() !== session) throw new Error('session changed')

  const res = await fetch(`${API_BASE_URL}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(request),
    signal: path.startsWith('/media/') ? session.mediaSignal : undefined,
  })
  if (getSession() !== session) throw new Error('session changed')
  if (!res.ok) throw new RestError(`POST ${path} failed`, res.status)

  const body = await res.json()
  const deadline = session.policy?.absolute_exp ?? session.expiresAt
  if (getSession() !== session || deadline <= Date.now() / 1000) throw new Error('session changed')
  if (path !== '/media/read') return openRestResponse<T>(session.rest, session.sessionId, seq, path, body)
  const value = await mediaFrame(session, seq, path, body)
  if (getSession() !== session || deadline <= Date.now() / 1000) throw new Error('session changed')
  return value as T
}

export class RestError extends Error {
  constructor(
    message: string,
    /** 401 信封不过 · 403/409/400 业务错 · 500 服务端故障(见 service/docs/rest.md) */
    readonly status: number,
  ) {
    super(message)
  }
}

export type OperationMode = 'trial' | 'live'

export interface Profile {
  operation_mode?: OperationMode
  name: string
  nickname: string
  points: number
  /** 由服务器按 CHIP_ADMIN_NAME 判断，前端只据此显示筹码管理入口。 */
  is_admin?: boolean
}

export interface ChipGrantRow {
  created_at: string
  admin: string
  admin_uid: number
  target_uid: number
  grant_key: string
  reason: string | null
  nickname: string
  amount: number
  room: string
  /** 新发放固定为 account。seat 与 after_hand 仅见于历史记录。 */
  applied: 'seat' | 'after_hand' | 'account'
}

export interface ChipGrantTotal {
  nickname: string
  total: number
  count: number
}

/** 加筹码账本(只有管理员能看,别人 403)。新 → 旧。 */
export function fetchChipGrants(limit?: number): Promise<{ grants: ChipGrantRow[]; totals: ChipGrantTotal[] }> {
  return postSealed('/admin/grants', defined({ limit }))
}

export function fetchProfile(): Promise<Profile> {
  return postSealed<Profile>('/user/me', {})
}

/**
 * 改密码。要验旧密码是第二因子:光有会话 token 改不动密码,盗到 token 的人锁不死真用户。
 *
 * 失败按 RestError.status 分:401 信封没过(用新 seq 重试一次再判要不要重登)· 403 旧密码错或该账号未启用密码
 * · 400 缺参或新密码不符合要求 · 500 服务端。
 *
 * 改成功会**吊销该账号在别处的会话**(0097),当前这个留着;那些设备的 ws 会在下一帧被 4401 关掉。
 */
export function changePassword(oldPassword: string, newPassword: string): Promise<{ status: string }> {
  return postSealed<{ status: string }>('/user/password', {
    old_password: oldPassword,
    new_password: newPassword,
  })
}

/**
 * 改昵称。**只有在大厅(不在任何房间)时才允许**——昵称是服务器房间状态的键,在房中改会让键错乱。
 *
 * 失败按 RestError.status 分:401 信封没过 · 403 人还在房里 · 409 昵称被占(或并发改名输了)
 * · 400 空/首尾带空白/超 50 字/与现名相同 · 500 服务端。
 * 成功后返回的 nickname 是权威值,要拿它去更新本地的「我是谁」。
 */
export function changeNickname(newNickname: string): Promise<{ status: string; nickname: string }> {
  return postSealed<{ status: string; nickname: string }>('/user/nickname', { new_nickname: newNickname })
}

/**
 * 登出:让服务器吊销这个会话。
 *
 * 不调它的话「退出」只是清本地——服务器上那把 session_token 一直有效到 SESSION_TTL 自然到期,
 * 谁拿到它都还能照常收发(0097 / BUG-8)。只吊销当前这一个会话,别的设备不受影响。
 */
export function logout(): Promise<{ status: string }> {
  return postSealed<{ status: string }>('/user/logout', {})
}

// ── 账户积分申请，结果由服务器通过 ws 私发 ──

export interface ChipRequestRow {
  id: number
  uid?: number
  nickname: string
  amount: number
}

/** 每人同时一张申请，已有待批的回 409。 */
export function postChipRequest(amount: number): Promise<{ id: number; amount: number }> {
  return postSealed('/chips/request', { amount })
}

/** 撤回自己待批的申请。 */
export function postCancelChipRequest(): Promise<{ status: string }> {
  return postSealed('/chips/cancel', {})
}

/** 额度由服务器按账户与已确认桌额合计计算，局中不能用剩余筹码反推。 */
export function fetchMyChipRequest(): Promise<{
  operation_mode?: OperationMode
  pending: { id: number; amount: number } | null
  in_room: boolean
  issuing: boolean
  withdrawal: Withdrawal | null
  points: number
  holding_limit: number
  grant_capacity: number
}> {
  return postSealed('/chips/mine', {})
}

/** 管理员:全部待批申请(旧 → 新)。别人 403。 */
export async function fetchPendingChipRequests(): Promise<ChipRequestRow[]> {
  return (await postSealed<{ requests: ChipRequestRow[] }>('/admin/requests', {})).requests
}

/** 管理员:批准 / 拒绝。已被处理过回 409。 */
export function postResolveChipRequest(id: number, approve: boolean): Promise<{ status: string }> {
  return postSealed('/admin/resolve', { id, approve })
}
