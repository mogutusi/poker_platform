// 界面操作 → ClientMessage。每个函数只负责发一条命令就结束:
// 界面等服务器回事件再变,不抢先改本地状态(见 docs/architecture.md 不变量 1)。

import {
  fetchMyChipRequest,
  fetchPendingChipRequests,
  fetchProfile,
  postCancelChipRequest,
  postChipRequest,
  postResolveChipRequest,
  RestError,
} from '@/transport/rest'
import type { PlayerActionType } from '@/types/wire.gen'
import { decideJoinMessage } from './joinFlow'
import { connect, disconnect, send, type AuthLostReason, type ConnectionState } from '@/transport/ws'
import {
  applyServerMessage,
  getRoomState,
  isMyTurn,
  markActionPending,
  markBuyInPending,
  markPausePending,
  markSitOutRequest,
  myPlayer,
  mySeat,
  removeChipRequest,
  resetRoom,
  setChipRequests,
  setConnection,
  setMe,
  setMyChipRequest,
  setGrantStatus,
  topUpQuote,
} from './room'

/**
 * 连上 ws 并进入房间。
 *
 * 顺序:先取自己的昵称(要靠它判断哪个座位是我的),再连 ws,连上后发 join_room。
 * 房间不存在时后端会动态建房(见 service/docs/core.md 房间生命周期)。
 */
/**
 * 连上 ws 并进入房间。返回一个取消函数。
 *
 * 必须可取消:本函数要先 await 一次 REST 拿昵称,而组件可能在这期间就卸载了
 * (React 严格模式下开发期 effect 会跑两遍,必然撞上)。不取消的话,await 回来后
 * 仍会去连一条没人要的连接。
 */
export async function enterRoom(
  room: string,
  onAuthLost: (reason: AuthLostReason) => void,
  isCancelled: () => boolean = () => false,
): Promise<void> {
  const profile = await fetchProfile()
  if (isCancelled()) return
  setMe(profile.nickname, profile.is_admin ?? false, profile.operation_mode ?? 'live')

  // 「先退再进」只做一次。做不成就把错误交给界面显示,不要反复重试转圈。
  let recovered = false
  // 本条连接上服务器最近一次快照说我在哪个房间。每次(重)连归零:新连接不该继承旧连接的判断。
  // 用途是分辨 ALREADY_IN_ROOM 的两种来路(见 joinFlow.ts)。
  let snapshotRoom: string | null = null

  /**
   * 处理「上一次会话的残留」。
   *
   * 上次在座时断线的用户,后端会保留他的座位(不变量 9:一个用户同时只在一个房间)。
   * 于是这次新连接触发的是**重连**路径:服务器先私发**旧房间**的快照,随后我们的
   * join_room 会被 ALREADY_IN_ROOM 拒。两种迹象都说明还挂在别处,先退掉再进。
   */
  function recoverFromStaleRoom(): void {
    if (recovered) return
    recovered = true
    send({ type: 'leave_room' })
    send({ type: 'join_room', room })
  }

  connect({
    onMessage: (msg) => {
      const decision = decideJoinMessage(msg, room, recovered, snapshotRoom)
      if (decision.kind === 'recover') {
        recoverFromStaleRoom()
        return
      }
      // 旧房间的快照不并进本地状态——那是要离开的房间。
      if (decision.kind === 'ignore') return
      if (msg.type === 'state_snapshot') snapshotRoom = msg.room
      applyServerMessage(msg)
    },
    onStateChange: (s: ConnectionState) => {
      setConnection(s)
      // 每次连上(含重连)都要 join_room。重连时它多半会被 ALREADY_IN_ROOM 拒——那是**故意**的:
      // 断线久过占座窗口的话,服务器早把我清出房间了,这条 join_room 正是自愈的那一下;而没被清掉时
      // 服务器已私发过快照,那条错误无害(joinFlow 据快照咽掉它,不再误判成「挂在别的房间」)。
      if (s === 'open') {
        recovered = false // 新连接重新给一次恢复机会
        snapshotRoom = null // 也不继承旧连接收到过的快照
        send({ type: 'join_room', room })
      }
    },
    onAuthLost: (reason) => {
      resetRoom()
      onAuthLost(reason)
    },
  })
}

/**
 * 只连 ws,不进任何房间。大厅用。
 *
 * 私信界面已移除，大厅这条连接现在的用处是:账号在别处登录 / 会话失效时
 * 大厅也能及时被踢回登录页(onAuthLost),以及去牌桌时复用同一条连接(见 transport/ws.ts)。
 *
 * 「我是谁」不在这里取:大厅本来就要拉一次 /user/me 填头像卡,由它顺手 setMe 即可,
 * 没必要为同一个昵称多发一个信封请求。
 */
export function connectLobby(onAuthLost: (reason: AuthLostReason) => void): void {
  connect({
    onMessage: (msg) => {
      // 重连时可能仍在座。接收快照和后续变化，供大厅提示回桌，绝不自动入座或切换准备状态。
      if (msg.type === 'state_snapshot' || getRoomState().room || msg.type === 'error' ||
          msg.type === 'chip_request_opened' || msg.type === 'chip_request_closed') applyServerMessage(msg)
    },
    onStateChange: setConnection,
    onAuthLost: (reason) => {
      resetRoom()
      onAuthLost(reason)
    },
  })
}

export function leaveRoom(): void {
  send({ type: 'leave_room' })
}

export function closeRoom(): void {
  disconnect()
  resetRoom()
}

/**
 * 清掉本地会话态:断连接 + 清房间。
 *
 * **这不是「登出」**,只是登出的本地那一半:服务器上的会话要靠 `rest.logout()` 吊销,
 * 光清本地的话那把 token 一直有效到 SESSION_TTL 到期(0097 / BUG-8)。调用方两件都要做。
 */
export function endLocalState(): void {
  disconnect()
  resetRoom()
}

/** 入座。wait_for_big_blind=true 是「等大盲免费」,false 是默认的「付盲即玩」。 */
export function sitDown(seat: number, waitForBigBlind: boolean): void {
  // 包括 ?seat= 指定的自动入座。传输层的座号从 0 开始。
  if (!Number.isInteger(seat) || seat < 0 || seat >= getRoomState().maxSeats) return
  send({ type: 'sit_down', seat, wait_for_big_blind: waitForBigBlind })
}

export function buyIn(seat: number, amount: number): void {
  const state = getRoomState()
  const me = mySeat(state)
  if (state.connection !== 'open' || state.buyInPending || !me || me.seat_position !== seat || me.points !== 0) return
  if ((state.handStatus !== null && myPlayer(state)) ||
      !Number.isSafeInteger(amount) || amount < state.buyInMin || amount > state.buyInMax) return
  send({ type: 'buy_in', seat, amount, expected_points: me.points })
  markBuyInPending()
}

/** 确认时再查一次。不能把上一手面板里的预约变成手尾即时买入，或覆盖后来确认的版本。 */
export function submitTopUp(quote: NonNullable<ReturnType<typeof topUpQuote>>, amount: number): boolean {
  const state = getRoomState()
  const current = topUpQuote(state)
  if (!current || state.buyInPending || current.reservation !== quote.reservation ||
      current.handId !== quote.handId || current.seat !== quote.seat || !Number.isSafeInteger(amount)) return false
  if (amount === 0) {
    if (!current.handId || !current.reservation.amount) return false
  } else if (amount < 1 || amount > current.limit || current.points !== quote.points) {
    return false
  }
  send({
    type: 'buy_in', seat: current.seat, amount, expected_points: current.points,
    ...(current.handId && { after_hand_id: current.handId, top_up_version: current.reservation.version }),
  })
  markBuyInPending()
  return true
}

export function setReady(ready: boolean, seat: number, configVersion: number): void {
  send({ type: 'set_user_status', status: ready ? 'ready_to_play' : 'sitting_in', seat, config_version: configVersion })
}

export function transferHost(target: string): void {
  send({ type: 'transfer_host', target })
}

export function startHand(seat: number): void {
  if (getRoomState().paused) return
  send({ type: 'start_hand', seat })
}

export function setTablePaused(paused: boolean): void {
  const state = getRoomState()
  if (!state.me || state.me !== state.host || state.connection !== 'open') return
  if (state.paused === paused || state.pausePending) return
  send({ type: 'set_paused', paused })
  markPausePending()
}

/**
 * 只提交用户按下按钮时看到的回合。不要临发送时给旧闭包换上最新回合号。
 * 点击间隔可能短于 React 重绘，发送前同步再查一次 store。
 * 跟注、加注、全下都传本街目标总额。
 */
export function playerAction(turnId: string, action: PlayerActionType, amount?: number): void {
  const state = getRoomState()
  if (state.connection !== 'open' || state.actionPending || !isMyTurn(state) || turnId !== state.turnId) return
  send({ type: 'player_action', turn_id: turnId, action, bet_amount: amount })
  markActionPending()
}

/**
 * 请求开一次免盲投票。
 *
 * 免盲 = 已入局玩家全票同意,免掉新人这次的入局盲(见 service/docs/rules.md ①)。
 * 开票者**不必是投票人**,新人可以自己请求。没有 new_here 候选或没有合格投票人时后端回
 * CANNOT_OPEN_VOTE;已有投票进行中是幂等的 no-op,不会重置已有的赞成票。
 */
export function openFreeEntryVote(): void {
  send({ type: 'open_free_entry_vote' })
}

/** 对进行中的免盲投票表态。全票 approve 才通过,任一 reject 立即失败。 */
export function voteFreeEntry(approve: boolean): void {
  send({ type: 'vote_free_entry', approve })
}

/**
 * 改小盲。大盲不单独设,由 2×小盲派生。
 *
 * 仅限当前主持人局间修改。后端按 gameconfig 核对上下限，越界回 INVALID_SMALL_BLIND。
 */
export function setSmallBlind(amount: number): void {
  send({ type: 'set_small_blind', amount })
}

/** 改房间默认买入额。约束同上,越界回 INVALID_BUY_IN。 */
export function setBuyIn(amount: number): void {
  send({ type: 'set_buy_in', amount })
}

/** 限制初次买入和输光后的重新买入。局中不能改。 */
export function setBuyInLimits(buyInMin: number, buyInMax: number): void {
  send({ type: 'set_buy_in_limits', buy_in_min: buyInMin, buy_in_max: buyInMax })
}

/** 「发两次」表态。全员同意才发两次;任何一人不同意或到时没表态,就只发一次。 */
export function voteRunItTwice(agree: boolean): void {
  send({ type: 'rit_vote', agree })
}

/** 开 / 关 7-2 奖励(房间设置,两手之间才能改,同盲注)。 */
export function setSevenDeuce(enabled: boolean): void {
  send({ type: 'set_seven_deuce', enabled })
}

/**
 * 申请积分走 REST，结果靠 ws 推送(chip_request_opened / closed)更新界面。
 * 失败(比如已经有一张待批的)把错误交给调用方显示。
 */
export async function requestChips(amount: number): Promise<void> {
  const before = getRoomState()
  const r = await postChipRequest(amount)
  const current = getRoomState()
  if (current.me === before.me && current.chipRequests === before.chipRequests) {
    setMyChipRequest({ id: r.id, nickname: current.me ?? '', amount: r.amount })
  }
}

export async function cancelChipRequest(): Promise<void> {
  const before = getRoomState()
  const mine = before.chipRequests.find((r) => r.nickname === before.me)
  if (!mine) return
  await postCancelChipRequest()
  if (getRoomState().me === before.me) removeChipRequest(mine.id)
}

/** 管理员:批准 / 拒绝。处理完先在本地收起,推送随后到达(重复无害)。 */
export async function resolveChipRequest(requestId: number, approve: boolean): Promise<void> {
  try {
    await postResolveChipRequest(requestId, approve)
  } catch (err) {
    // 限额、网络故障等情况仍需显示申请。状态冲突时重新获取权威列表。
    if (err instanceof RestError && err.status === 409) await loadChipRequests(true)
    throw err
  }
  removeChipRequest(requestId, approve)
}

let lastGrantQuery: symbol | null = null
/** 大厅、牌桌与钱包共用。以最近查询为准，不能覆盖查询期间收到的推送。 */
export async function loadChipRequests(isAdmin: boolean) {
  const token = lastGrantQuery = Symbol()
  const before = getRoomState()
  const { pending: mine, withdrawal, grant_capacity, points, holding_limit, in_room, issuing, operation_mode } = await fetchMyChipRequest()
  const mode = operation_mode ?? before.operationMode ?? 'live'
  const rows = isAdmin ? await fetchPendingChipRequests() : undefined
  const current = getRoomState()
  if (token === lastGrantQuery && current.me === before.me && current.chipRequests === before.chipRequests) {
    setGrantStatus(in_room, issuing, mode, { points, holding_limit, grant_capacity })
    if (rows) setChipRequests(rows)
    else setMyChipRequest(mine ? { id: mine.id, nickname: current.me ?? '', amount: mine.amount } : null)
  }
  return { withdrawal, grant_capacity }
}

/** 开 / 关「两手之间倒计时自动开下一手」(房间设置,两手之间才能改)。 */
export function setAutoNext(enabled: boolean): void {
  send({ type: 'set_auto_next', enabled })
}

/** 输光后的选择:add = 要补筹码(服务器多等 3 分钟),watch = 现在起身观战。离开牌桌用 leaveRoom。 */
export function bustChoice(choice: 'add' | 'watch'): void {
  send({ type: 'bust_choice', choice })
}

/** 发表情(0126):id 见 utils/memes.ts;服务器只认坐着的人,还限速。 */
export function sendEmote(emote: string): void {
  send({ type: 'send_emote', emote })
}

/** 兔子牌:看看这手没发出来的公共牌(全桌都看得到,只看不算)。 */
export function rabbitHunt(): void {
  send({ type: 'rabbit_hunt' })
}

/** 「下一手」:所有该打的人都点了就立刻开。 */
export function voteNextHand(): void {
  if (getRoomState().paused) return
  send({ type: 'next_hand_vote' })
}

/** 「+10 秒」。 */
export function extendNextHand(): void {
  if (getRoomState().paused) return
  send({ type: 'extend_next_hand' })
}

/** 暂离:之后的手不发我牌(倒计时也不等我);回来就接着打。 */
export function setSittingOut(out: boolean, seat: number): void {
  const state = getRoomState()
  const me = mySeat(state)
  if (state.connection !== 'open' || !me || me.seat_position !== seat || me.status === 'offline') return
  if ((me.status === 'sitting_out' || state.sittingOutNext) === out) return
  if (state.sitOutRequest && state.sitOutRequest !== 'failed') return
  const cancel = !out && state.sittingOutNext
  try {
    send({
      type: 'set_user_status', status: out ? 'sitting_out' : 'sitting_in', seat,
      ...(cancel && { cancel_sit_out: true }),
    })
  } catch {
    markSitOutRequest('failed')
    return
  }
  markSitOutRequest(out ? 'sent' : cancel ? 'cancelling' : 'returning')
}

/** 两手之间亮牌:0 = 左边那张,1 = 右边那张,[0, 1] 全亮。盖牌什么都不用发。 */
export function showCards(cards: number[]): void {
  send({ type: 'show_cards', cards })
}
