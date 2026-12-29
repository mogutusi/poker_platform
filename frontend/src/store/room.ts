// 房间状态:StateSnapshot 是整份真相,其余事件是它的增量(见 docs/state.md)。
//
// 这里**不复算任何规则**——谁能行动、底池怎么分、谁赢,全部以服务器发来的字段为准。
// 前端只做展示层面的推导(比如把 acting_position 换算成高亮哪个座位)。
//
// 用 useSyncExternalStore 的订阅模型,不引入状态库:状态更新只有一个入口(服务器消息),
// 组件只读不写,没必要上更重的方案。

import type {
  Card,
  ChipRequestClosed,
  ErrorCode,
  HandStatus,
  NickAmount,
  PlayerView,
  RoomStatus,
  SeatView,
  ServerMessage,
  ShowdownReveal,
  SevenDeuceBounty,
  TopUpStatus,
} from '@/types/wire.gen'
import type { ChipRequestRow, OperationMode } from '@/transport/rest'
import type { ConnectionState } from '@/transport/ws'
import { MAX_TABLE_SEATS } from '@/utils/positions'

export interface LastAction {
  kind: 'fold' | 'check' | 'call' | 'bet' | 'raise' | 'allin'
  amount: number
  /**
   * 这一下之后本街是第几注:1 = 第一注(preflop 的大盲 / 翻后的 bet),2 = 加注,3 = 3-bet,4 = 4-bet…
   * 只有主动加大的动作(bet / raise / 加大的 all-in)才有意义;跟注、过牌、弃牌带的是当时的值。纯展示。
   */
  level: number
}

export interface RoomState {
  /** 已进入的房间;null 表示还没 join_room 成功。 */
  room: string | null
  host: string | null
  /** 主持人暂停下一手，不打断已经开始的手牌。 */
  paused: boolean
  pausePending: boolean
  configVersion: number
  requireManualStart: boolean
  /** 自己的昵称,由 /user/me 取得;用来判断哪个座位是我的。 */
  me: string | null

  maxSeats: number
  buttonPosition: number
  smallBlind: number
  bigBlind: number
  buyIn: number
  /** 入座和输光后的买入范围。仍有筹码时，补码上限取全桌最高筹码。 */
  buyInMin: number
  buyInMax: number
  roomStatus: RoomStatus

  seats: SeatView[]
  watchers: string[]

  handStatus: HandStatus | null
  board: Card[]
  pot: number
  actingPosition: number | null
  turnId: string | null
  actionPending: boolean
  buyInPending: boolean
  /** 只保存本人的预约。手尾保留 handId 用于核对到账回执，重连后等快照恢复。 */
  topUp: { handId: string | null; amount: number; version: number } | null
  topUpResult: Pick<TopUpStatus, 'status' | 'amount' | 'requested' | 'reason'> | null
  /** 本人已确认的局中暂离预约。撤销失败时保留，实际座位状态仍以服务器为准。 */
  sittingOutNext: boolean
  sitOutRequest: 'sent' | 'cancelling' | 'returning' | 'failed' | null
  /** 快照里的公共牌已经发出，重连时不要再等几秒动画。 */
  boardFromSnapshot: boolean
  players: PlayerView[]
  /** 本街当前需要跟到的额度。服务器给的,前端不推(见 changes/0087)。 */
  lastBet: number
  /** 自愿加注的合法下限(本街目标总额)。规则是 `last_bet + max(last_raise_size, BB)`,
   *  但**公式在服务器**——前端只显示这个数,不自己套式子(见 changes/0088 / BUG-19)。
   *  all-in 不受它限制:筹码不够时可以直接推全部。 */
  minRaiseTo: number
  /** 只有自己的底牌;别人的底牌只在摊牌时经 HandShowDown 出现。 */
  yourHoleCards: [Card, Card] | null

  reveals: ShowdownReveal[]
  /** 普通摊牌由服务器指定先亮的人。全下或旧服务器不分先后。 */
  firstToShow: string | null
  /**
   * 本街每个人最近一次的动作,只为在座位旁边显示「Check / Call 4 / Raise to 12」这类气泡。
   * 由 player_acted 推出的**展示文案**,不参与任何规则判断;换街、新一手、快照时清空。
   */
  lastActions: Record<string, LastAction>
  /** 本街已经到了第几注(见 LastAction.level)。新一手 = 1(大盲算第一注),换街 = 0。纯展示。 */
  betLevel: number
  lastResult: { winnings: NickAmount[]; refunds: NickAmount[] } | null

  freeEntryVote: { candidates: string[]; voters: string[]; approvals: string[] } | null
  /** 上一次免盲投票的结果(服务器给的 passed / waived)。展示后由 UI 清掉;新一手也会清。
   *  此前这条事件只被用来关面板,结果直接丢掉——投没投过、谁被免了,界面上一个字都没有。 */
  lastVoteResult: { passed: boolean; waived: string[] } | null

  /** 是否开了 7-2 奖励(房间设置,服务器给)。 */
  sevenDeuce: boolean
  /** 两手之间是否倒计时自动开下一手(房间设置,默认开)。 */
  autoNext: boolean
  /** 每次行动的时限(秒),快照给;倒计时只是展示,超时由服务器裁定。 */
  actionTimeout: number
  /** 这一回合开始的本地时刻(ms)。快照时按服务器剩余时长还原，不依赖两端时钟一致。 */
  turnStartedAt: number | null
  /** 全下后的「发两次」表态窗口;null = 没在问。startedAt 是本地时刻,只用于画倒计时。 */
  rit: { players: string[]; agreed: string[]; timeoutS: number; startedAt: number } | null
  /** 本手「发两次」的结果:null = 没问过,true = 发两次,false = 只发一次。新一手清空。 */
  ritTwice: boolean | null
  /** 发两次时的第二块公共牌(摊牌时服务器给);只发一次时为空。 */
  secondBoard: Card[]
  /** 每块牌面上牌力最大的人(服务器给,只用来高亮赢的那 5 张)。boardWinners2 是发两次的第二块。 */
  boardWinners: string[]
  boardWinners2: string[]
  /** 单挑中途亮过哪一张:亮过就锁定那一张(收回后也只能再亮它)。新一手清空。 */
  myShowLock: 0 | 1 | null
  /** 本手的 7-2 奖励(有人拿 7-2 赢了);新一手清空。 */
  bounty: SevenDeuceBounty | null
  /** 我是不是管理员(/user/me 给);只决定显不显示「批准申请」,真正的权限服务器再验。 */
  isAdmin: boolean
  operationMode: OperationMode | null
  /** 待批的加筹码申请(0117 起记在服务器库里)。管理员看到全部;普通玩家这里只有自己那张。 */
  chipRequests: ChipRequestRow[]
  /** 后端 /chips/mine 确认的状态，观战或断线留座也算在房。 */
  grantInRoom: boolean
  grantIssuing: boolean
  grantFunds: { points: number; holding_limit: number; grant_capacity: number } | null
  lastManagedGrant: ChipRequestClosed | null
  /** 我上一张申请的结果(批准 / 拒绝),界面提示几秒后清掉。 */
  myRequestResult: { outcome: 'approved' | 'rejected'; amount: number; at: number } | null
  /** 我输光了(服务器私发):在 deadline(本地时刻)前选补筹码 / 观战 / 离开,不选就自动起身观战。 */
  bustPrompt: { deadline: number; adding: boolean } | null
  /** 每个人最近发的表情(0126);n 每次加一,同一个表情连发也会重播 */
  emotes: Record<string, { id: string; n: number }>
  /** 兔子牌(这手没发出来的公共牌,有人点了才有):谁点的 + 本来会发的那几张。新一手清空。 */
  rabbit: { by: string; cards: Card[] } | null
  /** 两手之间的倒计时(服务器管):deadline 是本地时刻(收到时 now + remaining_ms)。 */
  nextHand: { deadline: number; votes: string[]; eligible: string[] } | null
  /**
   * 别人亮出来的底牌(两手之间主动亮的,可以只亮一张;7-2 奖励也会亮)。没亮的那张为 null。
   * 摊牌时自动亮的（先亮者、赢家或全下摊牌者）在 reveals 里。新一手清空。
   */
  shownCards: Record<string, [Card | null, Card | null]>

  connection: ConnectionState
  /** 最近一次服务器拒绝;展示后由 UI 清掉。 */
  lastError: { code: ErrorCode; detail: string | null } | null
}

const EMPTY: RoomState = {
  room: null,
  host: null,
  paused: false,
  pausePending: false,
  configVersion: 0,
  requireManualStart: false,
  me: null,
  maxSeats: MAX_TABLE_SEATS,
  buttonPosition: 0,
  smallBlind: 0,
  bigBlind: 0,
  buyIn: 0,
  buyInMin: 1,
  buyInMax: 1_000_000_000,
  roomStatus: 'pending_start',
  seats: [],
  watchers: [],
  handStatus: null,
  board: [],
  pot: 0,
  actingPosition: null,
  turnId: null,
  actionPending: false,
  buyInPending: false,
  topUp: null,
  topUpResult: null,
  sittingOutNext: false,
  sitOutRequest: null,
  boardFromSnapshot: false,
  players: [],
  lastBet: 0,
  minRaiseTo: 0,
  yourHoleCards: null,
  reveals: [],
  firstToShow: null,
  lastActions: {},
  betLevel: 0,
  lastResult: null,
  freeEntryVote: null,
  lastVoteResult: null,
  sevenDeuce: false,
  autoNext: true,
  actionTimeout: 45,
  turnStartedAt: null,
  rit: null,
  ritTwice: null,
  secondBoard: [],
  boardWinners: [],
  boardWinners2: [],
  myShowLock: null,
  bounty: null,
  isAdmin: false,
  operationMode: null,
  chipRequests: [],
  grantInRoom: false,
  grantIssuing: false,
  grantFunds: null,
  lastManagedGrant: null,
  myRequestResult: null,
  shownCards: {},
  nextHand: null,
  rabbit: null,
  bustPrompt: null,
  emotes: {},
  connection: 'idle',
  lastError: null,
}

let state: RoomState = EMPTY
const listeners = new Set<() => void>()

function set(patch: Partial<RoomState>): void {
  state = { ...state, ...patch }
  for (const l of listeners) l()
}

export function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export function getRoomState(): RoomState {
  return state
}

export function resetRoom(): void {
  state = EMPTY
  for (const l of listeners) l()
}

/** isAdmin 不传就保持原值(别的页面只更新昵称,不该把管理员标记冲掉)。 */
export function setMe(nickname: string, isAdmin?: boolean, mode?: OperationMode): void {
  set({ me: nickname, isAdmin: isAdmin ?? state.isAdmin, operationMode: mode ?? state.operationMode })
}

/** 管理员:整份待批申请(REST 拉到的)。普通玩家自己那张走 setMyChipRequest。 */
export function setChipRequests(rows: ChipRequestRow[]): void {
  set({ chipRequests: rows })
}

/** 我自己那张待批申请(null = 没有)。 */
export function setMyChipRequest(row: ChipRequestRow | null): void {
  const me = state.me
  const others = state.chipRequests.filter((r) => r.nickname !== me)
  set({ chipRequests: row ? [...others, { ...row, nickname: me ?? row.nickname }] : others })
}

export function setGrantStatus(inRoom: boolean, issuing: boolean, mode: OperationMode, funds: RoomState['grantFunds']): void {
  set({ grantInRoom: inRoom, grantIssuing: issuing, operationMode: mode, grantFunds: funds })
}

export function removeChipRequest(id: number, approved = false): void {
  const own = state.chipRequests.some((r) => r.id === id && r.nickname === state.me)
  set({
    chipRequests: state.chipRequests.filter((r) => r.id !== id),
    // 自批时 REST 只确认审批决定。到账推送可能先于 REST 回包，已关闭的申请不能重新冻结。
    grantIssuing: own ? approved : state.grantIssuing,
  })
}

/** 收起「申请已批准 / 被拒」的提示。 */
export function clearRequestResult(): void {
  if (state.myRequestResult) set({ myRequestResult: null })
}

/** 收起「输光了」的选择(筹码补上了 / 起身了)。 */
let emoteSeq = 0

export function clearBustPrompt(): void {
  if (state.bustPrompt) set({ bustPrompt: null })
}

/** 收起 7-2 奖励提示。 */
export function clearBounty(): void {
  if (state.bounty) set({ bounty: null })
}

export function setConnection(connection: ConnectionState): void {
  // 新连接在收到服务器快照前不能沿用掉线前的行动资格。
  set(connection === 'open' ? { connection } : {
    connection, turnId: null, turnStartedAt: null, sitOutRequest: null, pausePending: false, topUp: null,
  })
}

export function markActionPending(): void {
  set({ actionPending: true })
}

export function markBuyInPending(): void {
  set({ buyInPending: true, topUpResult: null })
}

export function clearTopUpResult(result: RoomState['topUpResult']): void {
  if (state.topUpResult === result) set({ topUpResult: null })
}

export function markSitOutRequest(request: NonNullable<RoomState['sitOutRequest']>): void {
  set({ sitOutRequest: request })
}

export function markPausePending(): void {
  set({ pausePending: true })
}

/** 关掉结算面板。新一手开始时 hand_started 会自己清,这个是给用户手动关的。 */
export function clearResult(): void {
  if (state.lastResult) set({ lastResult: null })
}

/** 关掉免盲投票结果提示。同上,新一手也会自己清。 */
export function clearVoteResult(): void {
  if (state.lastVoteResult) set({ lastVoteResult: null })
}

export function clearError(): void {
  if (state.lastError) set({ lastError: null })
}

/** 我的座位;不在座返回 null。 */
export function mySeat(s: RoomState = state): SeatView | null {
  if (!s.me) return null
  return s.seats.find((seat) => seat.nickname === s.me) ?? null
}

/** 大厅可能先收到重连快照、再拿到本人的昵称。仅在两者都已确认时引导回桌。 */
export function retainedSeat(s: RoomState) {
  const seat = mySeat(s)
  if (!s.room || !seat) return null
  return {
    room: s.room,
    number: seat.seat_position + 1,
    sittingOut: seat.status === 'sitting_out',
    activeHand: s.handStatus !== null && !!s.yourHoleCards,
  }
}

export type SeatReadiness = 'ready' | 'waiting' | 'out' | 'offline' | 'buy-in'

/** 手动开局看座位状态，自动开局倒计时看这一次的「下一手」投票。 */
export function seatReadiness(seat: SeatView, next: RoomState['nextHand']): SeatReadiness | null {
  if (seat.status === 'offline') return 'offline'
  if (seat.status === 'sitting_out') return 'out'
  if (seat.points <= 0) return 'buy-in'
  if (next) {
    if (!next.eligible.includes(seat.nickname)) return null
    return next.votes.includes(seat.nickname) ? 'ready' : 'waiting'
  }
  return seat.status === 'ready_to_play' ? 'ready' : 'waiting'
}

/** 同服务端 next_eligible。未买入、暂离与断线保座都不阻塞手动开局。 */
export function canStartHand(s: RoomState): boolean {
  if (s.paused || s.handStatus !== null || s.nextHand || s.connection !== 'open') return false
  const eligible = s.seats.filter((seat) =>
    seat.points > 0 && (seat.status === 'sitting_in' || seat.status === 'ready_to_play'))
  return eligible.length >= 2 && eligible.some((seat) => seat.nickname === s.me) &&
    eligible.every((seat) => seat.status === 'ready_to_play')
}

/** 我在这一手里的 Player;没在这手里返回 null。 */
export function myPlayer(s: RoomState = state): PlayerView | null {
  if (!s.me) return null
  return s.players.find((p) => p.nickname === s.me) ?? null
}

/** 在手含弃牌和全下，按当前可见的剩余筹码算。两手之间必须忽略留作展示的上一手 players。 */
export function topUpQuote(s: RoomState) {
  const seat = mySeat(s)
  if (!seat || !s.topUp || seat.status === 'offline' || s.connection !== 'open') return null
  const inHand = s.handStatus !== null
  const mine = inHand ? myPlayer(s) : null
  if (inHand ? !mine || !s.topUp.handId : seat.points <= 0) return null
  const stacks = new Map(inHand ? s.players.map(p => [p.nickname, p.points]) : [])
  const highest = Math.max(...s.seats.map(p => stacks.get(p.nickname) ?? p.points))
  const points = mine?.points ?? seat.points
  return {
    seat: seat.seat_position, points, highest, limit: highest - points,
    handId: inHand ? s.topUp.handId : null, reservation: s.topUp,
  }
}

/**
 * 当前该行动的玩家。
 *
 * **`acting_position` 是 `players[]` 的下标,不是座位号**(见 service/docs/wire-protocol-guide.md)。
 * 两者只有在「每个人的座位号恰好等于其行动序下标」时才相等,一般情况下不等——
 * players 按行动序排([0]=小盲),座位号是桌上的物理位置。
 */
export function actingPlayer(s: RoomState = state): PlayerView | null {
  if (s.actingPosition === null) return null
  return s.players[s.actingPosition] ?? null
}

/** 是否轮到我行动。判据只看服务器给的 acting_position,不自己推。 */
export function isMyTurn(s: RoomState = state): boolean {
  const acting = actingPlayer(s)
  return acting !== null && acting.nickname === s.me
}

/**
 * 把一条服务器消息并进状态。
 *
 * 收到 StateSnapshot 一律**整份替换**,不与本地合并——失去同步时靠重连拿新快照修复,
 * 不靠本地打补丁(见 docs/architecture.md 不变量 2)。
 */
export function applyServerMessage(msg: ServerMessage): void {
  switch (msg.type) {
    case 'state_snapshot': {
      const now = Date.now()
      const startedAt = (seconds: number) => now - (seconds * 1000 - (msg.remaining_ms ?? 0))
      const next = msg.next_hand
      set({
        turnId: msg.turn_id,
        actionPending: false,
        buyInPending: false,
        topUp: msg.hand_id === undefined ? null : {
          handId: msg.hand_id, amount: msg.top_up_amount ?? 0, version: msg.top_up_version ?? 0,
        },
        topUpResult: null,
        sittingOutNext: msg.sitting_out_next ?? false,
        sitOutRequest: null,
        boardFromSnapshot: true,
        bustPrompt: msg.bust_remaining_ms == null ? null : {
          deadline: now + msg.bust_remaining_ms, adding: msg.bust_adding ?? false,
        },
        nextHand: !msg.paused && next?.active
          ? { deadline: now + (next.remaining_ms ?? 0), votes: next.votes ?? [], eligible: next.eligible ?? [] }
          : null,
        myShowLock: null,
        ritTwice: null,
        boardWinners: [],
        boardWinners2: [],
        bounty: null,
        room: msg.room,
        host: msg.host,
        paused: msg.paused ?? false,
        pausePending: false,
        configVersion: msg.config_version ?? 0,
        requireManualStart: msg.require_manual_start ?? false,
        maxSeats: Math.min(MAX_TABLE_SEATS, msg.max_seats),
        buttonPosition: msg.button_position,
        smallBlind: msg.small_blind,
        bigBlind: msg.big_blind,
        buyIn: msg.buy_in,
        buyInMin: msg.buy_in_min ?? 1,
        buyInMax: msg.buy_in_max ?? 1_000_000_000,
        roomStatus: msg.room_status,
        seats: msg.seats,
        watchers: msg.watchers,
        handStatus: msg.hand_status,
        board: msg.board,
        pot: msg.pot,
        actingPosition: msg.acting_position,
        players: msg.players,
        yourHoleCards: msg.your_hole_cards,
        lastBet: msg.last_bet,
        minRaiseTo: msg.min_raise_to,
        // 进行中的免盲投票也在快照里(0088 / BUG-9):重连和顶替只发快照、不重发投票事件,
        // 不投影的话面板会凭空消失,而全票制下少一个人表态就是永久卡住。
        freeEntryVote: msg.free_entry_vote
          ? {
              candidates: msg.free_entry_vote.candidates,
              voters: msg.free_entry_vote.voters,
              approvals: msg.free_entry_vote.approvals,
            }
          : null,
        reveals: [],
        firstToShow: null,
        lastActions: {},
        // 快照里没有本街的加注历史:有注就当作第一注,只影响气泡的颜色深浅
        betLevel: msg.last_bet > 0 ? 1 : 0,
        lastResult: null,
        sevenDeuce: msg.seven_deuce ?? false,
        autoNext: msg.auto_next ?? true,
        actionTimeout: msg.action_timeout ?? 45,
        turnStartedAt: msg.acting_position !== null ? startedAt(msg.action_timeout ?? 45) : null,
        rit: msg.rit
          ? { players: msg.rit.players, agreed: msg.rit.agreed, timeoutS: msg.rit.timeout_s, startedAt: startedAt(msg.rit.timeout_s) }
          : null,
        secondBoard: [],
        shownCards: {},
        rabbit: null,
      })
      break
    }

    case 'hand_started':
      set({
        topUp: msg.hand_id ? { handId: msg.hand_id, amount: 0, version: 0 } : null,
        turnId: msg.turn_id,
        actionPending: false,
        sittingOutNext: false,
        sitOutRequest: null,
        boardFromSnapshot: false,
        roomStatus: 'hand_started',
        requireManualStart: false,
        handStatus: 'pre_flop',
        buttonPosition: msg.button_position,
        smallBlind: msg.small_blind,
        bigBlind: msg.big_blind,
        players: msg.players,
        actingPosition: msg.acting_position,
        board: [],
        // 盲注已经下了,开局底池不是 0。这里曾硬写 0,于是界面整条 preflop 都显示「底池 0」,
        // 而同一时刻重连拿到的快照写着 3 —— 0087 在浏览器里正是被这个矛盾抓出来的。
        pot: msg.pot,
        lastBet: msg.last_bet,
        minRaiseTo: msg.min_raise_to,
        yourHoleCards: null,
        reveals: [],
        firstToShow: null,
        lastActions: {},
        betLevel: 1,
        lastResult: null,
        lastVoteResult: null, // 新一手开始,上一次投票的结果不再相关
        turnStartedAt: msg.turn_id ? Date.now() : null,
        rit: null,
        ritTwice: null,
        secondBoard: [],
        boardWinners: [],
        boardWinners2: [],
        myShowLock: null,
        bounty: null,
        shownCards: {},
        nextHand: null,
        rabbit: null,
      })
      break

    case 'hole_cards':
      set({ yourHoleCards: msg.cards })
      break

    case 'hand_status_changed':
      // 本街的下注态一律照服务器给的填。这里曾经自己推「换街了所以全清零」,而开局那条
      // status=PRE_FLOP 紧跟在 HandStarted 之后、盲注**已经下了** —— 一清零,整轮 preflop 的
      // lastBet 就是 0,Call 按钮发出去的 bet(0) 全被 ILLEGAL_ACTION 拒(0087 在浏览器里抓到)。
      // 推规则本来就是前端不该做的事(见 docs/architecture.md 不变量 1)。
      set({
        // 换街:上一街的动作气泡收起(同一条 status 重发时不清,免得 preflop 的盲注后气泡闪掉)
        lastActions: msg.status === state.handStatus ? state.lastActions : {},
        betLevel: msg.status === state.handStatus ? state.betLevel : msg.status === 'pre_flop' ? 1 : 0,
        handStatus: msg.status,
        actionPending: msg.status === state.handStatus && state.actionPending,
        boardFromSnapshot: false,
        board: msg.board,
        lastBet: msg.last_bet,
        minRaiseTo: msg.min_raise_to,
        players: msg.players,
      })
      break

    case 'player_acted': {
      // 气泡文案:按「这一下之前」的 last_bet 区分跟注 / 下注 / 加注。纯展示,合法性早已由服务器裁定。
      const kind: LastAction['kind'] =
        msg.action === 'fold'
          ? 'fold'
          : msg.action === 'check'
            ? 'check'
            : msg.status === 'allin'
              ? 'allin'
              : msg.bet_amount <= state.lastBet
                ? 'call'
                : state.lastBet === 0
                  ? 'bet'
                  : 'raise'
      // 把注加大了(含加大的 all-in)就升一级:bet → raise → 3-bet → 4-bet …
      const level = msg.action !== 'fold' && msg.action !== 'check' && msg.bet_amount > state.lastBet ? state.betLevel + 1 : state.betLevel
      set({
        turnId: msg.turn_id,
        // 换街时 player_acted 比新公共牌先到一帧。即使还是同一人先行动，也要等牌面更新。
        actionPending: msg.hand_status !== state.handStatus || (state.actionPending && msg.turn_id === state.turnId),
        lastActions: { ...state.lastActions, [msg.nickname]: { kind, amount: msg.bet_amount, level } },
        betLevel: level,
        players: state.players.map((p) =>
          p.seat_position === msg.seat_position
            ? { ...p, bet_amount: msg.bet_amount, points: msg.points, status: msg.status }
            : p,
        ),
        pot: msg.pot,
        lastBet: msg.last_bet,
        minRaiseTo: msg.min_raise_to,
        actingPosition: msg.acting_position,
        turnStartedAt: msg.acting_position === null ? null : msg.turn_id === state.turnId ? state.turnStartedAt : Date.now(),
      })
      break
    }

    case 'hand_show_down':
      set({
        handStatus: 'showdown',
        boardFromSnapshot: false,
        board: msg.board,
        reveals: msg.reveals,
        firstToShow: msg.first_to_show && msg.reveals[0]?.nickname === msg.first_to_show
          ? msg.first_to_show : null,
        secondBoard: msg.second_board ?? [],
        boardWinners: msg.board_winners ?? [],
        boardWinners2: msg.board_winners2 ?? [],
        actingPosition: null,
        turnId: null,
        actionPending: false,
        turnStartedAt: null,
        rit: null,
      })
      break

    case 'hand_ended': {
      // 结算后的座位筹码照服务器给的写(BUG-20)。此前这条消息不带筹码,seats[].points 只有快照和
      // 买入会更新,于是座位卡片上的数字从入座起就再也不动。按**昵称**匹配,不按座位号(0105 的
      // 教训:座位号跨手会易主;stacks 里本手离桌者的条目会被同批随后的 user_left 连座位一起移除)。
      // 不在 stacks 里的座位(局中入座、没被发牌的人)分毫不动——stacks 的集合是本手参与者,不是全桌。
      const settled = new Map(msg.stacks.map((x) => [x.nickname, x.points]))
      set({
        handStatus: null,
        topUp: state.topUp && { ...state.topUp, amount: 0 },
        sittingOutNext: false,
        roomStatus: 'pending_start',
        actingPosition: null,
        turnId: null,
        actionPending: false,
        turnStartedAt: null,
        rit: null,
        seats: state.seats.map((s) => (settled.has(s.nickname) ? { ...s, points: settled.get(s.nickname)! } : s)),
        lastResult: { winnings: msg.winnings, refunds: msg.refunds },
      })
      break
    }

    case 'user_joined':
      set({ watchers: state.watchers.includes(msg.nickname) ? state.watchers : [...state.watchers, msg.nickname] })
      break

    case 'host_changed':
      set({ host: msg.host, pausePending: false })
      break

    case 'table_pause_changed':
      set({ paused: msg.paused, pausePending: false, nextHand: msg.paused ? null : state.nextHand })
      break

    case 'user_left':
      set({
        ...(msg.nickname === state.me && { sittingOutNext: false, sitOutRequest: null }),
        watchers: state.watchers.filter((n) => n !== msg.nickname),
        seats: state.seats.filter((s) => s.nickname !== msg.nickname),
      })
      break

    case 'user_status_changed': {
      // 这条事件兼三种情形,不能只在已有座位里找人改状态:
      //   观战 → 入座:seats 里还没有他,要**新增**一条(这一条最初漏了,观战者点入座后界面毫无反应)
      //   在座内变状态(ready / sit-out / 断线):就地改
      //   起身 → 观战:seat_position 为 null,要把他从 seats 里**移除**
      if (msg.seat_position === null) {
        set({
          ...(msg.nickname === state.me && { sittingOutNext: false, sitOutRequest: null }),
          seats: state.seats.filter((s) => s.nickname !== msg.nickname),
          watchers: state.watchers.includes(msg.nickname) ? state.watchers : [...state.watchers, msg.nickname],
        })
        break
      }
      // new_here 一律照抄服务器(0084 起这条消息带它)。此前这里硬写 true,是前端在替服务器裁定规则
      // ——虽然当时恰好猜对(_sit_down 建的座位确实 new_here=true),但它是猜,而且打完一手就过期:
      // 服务端在 _start_hand 末尾重标 new_here 时以前不发任何事件。现在它会发,照收即可。
      const newHere = msg.new_here ?? false
      const known = state.seats.find((s) => s.nickname === msg.nickname)
      const seats = known
        ? state.seats.map((s) =>
            s.nickname === msg.nickname
              ? { ...s, status: msg.status, seat_position: msg.seat_position!, new_here: newHere }
              : s,
          )
        : [
            ...state.seats,
            // 新入座的人:筹码要等 player_bought_in 或下一次快照才知道,先记 0。
            { seat_position: msg.seat_position, nickname: msg.nickname, status: msg.status, points: 0, new_here: newHere },
          ]
      set({
        seats,
        watchers: state.watchers.filter((n) => n !== msg.nickname),
        ...(msg.nickname === state.me && {
          sittingOutNext: msg.sitting_out_next ?? false,
          // 结算先到时，可能先收到暂离生效，再收到取消后回桌的确认。
          sitOutRequest: state.sitOutRequest === 'cancelling' && msg.status === 'sitting_out'
            ? state.sitOutRequest : null,
        }),
      })
      break
    }

    case 'top_up_status': {
      const reservation = state.topUp
      const settled = msg.status === 'applied' || msg.status === 'skipped'
      if (!reservation || msg.hand_id !== reservation.handId || msg.version < reservation.version ||
          settled !== (state.handStatus === null)) return
      set({
        topUp: { handId: msg.hand_id, amount: msg.status === 'scheduled' ? msg.amount : 0, version: msg.version },
        buyInPending: false,
        topUpResult: msg.status === 'scheduled' ? null : msg,
      })
      break
    }

    case 'player_bought_in':
      set({
        buyInPending: state.buyInPending && msg.nickname !== state.me,
        ...(msg.nickname === state.me && state.buyInPending && (mySeat()?.points ?? 0) > 0 && {
          topUpResult: { status: 'applied' as const, amount: msg.amount, requested: msg.amount, reason: '' },
        }),
        seats: state.seats.map((s) =>
          s.seat_position === msg.seat_position ? { ...s, points: msg.seat_points } : s,
        ),
      })
      break

    case 'room_config_changed':
      set({
        configVersion: msg.config_version ?? 0,
        requireManualStart: true,
        nextHand: null,
        seats: state.seats.map((s) => s.status === 'ready_to_play' ? { ...s, status: 'sitting_in' } : s),
        smallBlind: msg.small_blind, bigBlind: msg.big_blind, buyIn: msg.buy_in, sevenDeuce: msg.seven_deuce ?? false, autoNext: msg.auto_next ?? true,
        buyInMin: msg.buy_in_min ?? state.buyInMin, buyInMax: msg.buy_in_max ?? state.buyInMax,
      })
      break

    case 'rit_offered':
      // 全下了:服务器问在局的人要不要发两次。行动倒计时让位给表态倒计时。
      set({
        rit: { players: msg.players, agreed: [], timeoutS: msg.timeout_s, startedAt: Date.now() },
        actingPosition: null,
        turnId: null,
        actionPending: false,
        turnStartedAt: null,
      })
      break

    case 'rit_voted':
      if (state.rit && msg.agree && !state.rit.agreed.includes(msg.nickname)) {
        set({ rit: { ...state.rit, agreed: [...state.rit.agreed, msg.nickname] } })
      }
      break

    case 'rit_resolved':
      set({ rit: null, ritTwice: msg.twice })
      break

    case 'seven_deuce_bounty': {
      // 奖励已经从各家扣、给赢家加——座位筹码以随后的 hand_ended.stacks 为准,这里只留给界面播报。领奖要亮牌。
      // 已进入摊牌序列时由 reveals 按顺序翻牌，不能用领奖消息提前覆盖中途自愿亮的单张。
      set({
        bounty: msg,
        shownCards: state.reveals.some(r => r.nickname === msg.nickname)
          ? state.shownCards
          : { ...state.shownCards, [msg.nickname]: [msg.hole_cards[0], msg.hole_cards[1]] },
      })
      break
    }

    case 'next_hand_countdown':
      set({
        nextHand: !state.paused && msg.active
          ? { deadline: Date.now() + (msg.remaining_ms ?? 0), votes: msg.votes ?? [], eligible: msg.eligible ?? [] }
          : null,
      })
      break

    case 'emote_shown':
      emoteSeq += 1
      set({ emotes: { ...state.emotes, [msg.nickname]: { id: msg.emote, n: emoteSeq } } })
      break

    case 'busted_prompt':
      set({ bustPrompt: { deadline: Date.now() + msg.seconds * 1000, adding: msg.adding ?? false } })
      break

    case 'rabbit_hunted':
      set({ rabbit: { by: msg.nickname, cards: msg.cards ?? [] } })
      break

    case 'cards_shown': {
      // 两张都是 null = 收回了(单挑中途亮的那张可以收回)
      const rest = { ...state.shownCards }
      delete rest[msg.nickname]
      const lock = msg.nickname === state.me && state.handStatus !== null && state.myShowLock === null
        ? msg.left ? 0 : msg.right ? 1 : null
        : state.myShowLock
      set({
        shownCards:
          msg.left || msg.right ? { ...rest, [msg.nickname]: [msg.left ?? null, msg.right ?? null] } : rest,
        myShowLock: lock,
      })
      break
    }

    case 'chip_request_opened':
      set({
        chipRequests: [
          ...state.chipRequests.filter((r) => r.id !== msg.id),
          { id: msg.id, nickname: msg.nickname, amount: msg.amount },
        ],
      })
      break

    case 'chip_request_closed': {
      const patch: Partial<RoomState> = { chipRequests: state.chipRequests.filter((r) => r.id !== msg.id) }
      if (state.isAdmin) patch.lastManagedGrant = msg
      if (msg.nickname === state.me) patch.grantIssuing = false
      if (msg.nickname === state.me && msg.outcome !== 'cancelled') {
        // 到账只使账户查询失效。桌额、补码预约、行动权均由独立的牌局消息维护。
        if (msg.outcome === 'approved') patch.grantFunds = null
        patch.myRequestResult = { outcome: msg.outcome, amount: msg.amount, at: Date.now() }
      }
      set(patch)
      break
    }

    case 'free_entry_vote_updated':
      set({ freeEntryVote: { candidates: msg.candidates, voters: msg.voters, approvals: msg.approvals } })
      break

    case 'free_entry_vote_closed':
      // 关面板,同时把结果留下来给界面显示。服务器已经说了 passed / waived,丢掉不用的话
      // 用户只会看到面板凭空消失,不知道自己那一票有没有起作用、谁被免了(0089)。
      set({ freeEntryVote: null, lastVoteResult: { passed: msg.passed, waived: msg.waived } })
      break

    case 'error':
      set({
        actionPending: state.actionPending && msg.rejected_turn_id !== state.turnId,
        buyInPending: state.buyInPending && !msg.rejected_buy_in,
        sitOutRequest: msg.rejected_sit_out ? null : state.sitOutRequest,
        pausePending: false,
        lastError: { code: msg.code, detail: msg.detail ?? null },
      })
      break

    default:
      // 还没接的消息静默忽略,不当成错误。
      break
  }
}
