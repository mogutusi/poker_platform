// 房间状态归并的单测。重点是那些「一旦搞错就会和服务器分叉」的规则:
// 快照整份替换、街道推进要清本街投入、别人的底牌只在摊牌出现。

import { beforeEach, describe, expect, it, vi } from 'vitest'
import {
  playerAction, buyIn, setReady, transferHost, connectLobby, sendEmote, sitDown, setSittingOut,
  setTablePaused, startHand, voteNextHand, extendNextHand, submitTopUp,
} from './actions'
import { connect, send } from '@/transport/ws'

vi.mock('@/transport/ws', () => ({ send: vi.fn(), connect: vi.fn() }))
import type { StateSnapshot } from '@/types/wire.gen'
import {
  actingPlayer,
  canStartHand,
  applyServerMessage,
  clearResult,
  getRoomState,
  isMyTurn,
  myPlayer,
  mySeat,
  resetRoom,
  retainedSeat,
  seatReadiness,
  topUpQuote,
  setConnection,
  setMe,
} from './room'
import { decideJoinMessage } from './joinFlow'

describe('座位准备状态', () => {
  const seat = { nickname: 'alice', points: 100, seat_position: 0, new_here: false, status: 'sitting_in' } as const
  const next = { deadline: 5000, votes: ['alice'], eligible: ['alice', 'bob'] }
  it('手动准备与下一手投票分开显示', () => {
    const ready = { ...seat, status: 'ready_to_play' } as const
    expect(seatReadiness(seat, null)).toBe('waiting')
    expect(seatReadiness(ready, null)).toBe('ready')
    expect(seatReadiness(ready, { ...next, votes: [] })).toBe('waiting')
    expect(seatReadiness(seat, next)).toBe('ready')
    expect(seatReadiness(seat, { ...next, eligible: ['bob'] })).toBeNull()
  })
  it('离线、暂离或无筹码优先于旧投票', () => {
    expect(seatReadiness({ ...seat, status: 'offline' }, next)).toBe('offline')
    expect(seatReadiness({ ...seat, status: 'sitting_out' }, next)).toBe('out')
    expect(seatReadiness({ ...seat, points: 0 }, next)).toBe('buy-in')
  })
})

function snapshot(over: Partial<StateSnapshot> = {}): StateSnapshot {
  return {
    type: 'state_snapshot', turn_id: 'turn-1', host: 'alice',
    room: 'dev',
    max_seats: 9,
    button_position: 0,
    small_blind: 10,
    big_blind: 20,
    buy_in: 1000,
    room_status: 'hand_started',
    // 故意让座位号 ≠ players 下标:alice 坐 3 号位是 players[0],bob 坐 5 号位是 players[1]。
    // acting_position 是 players 的下标,拿它当座位号用会在这里露馅。
    seats: [
      { seat_position: 3, nickname: 'alice', status: 'playing', points: 500, new_here: false },
      { seat_position: 5, nickname: 'bob', status: 'playing', points: 700, new_here: false },
    ],
    watchers: ['carol'],
    hand_status: 'pre_flop',
    board: [],
    pot: 30,
    last_bet: 20,
    min_raise_to: 40,
    acting_position: 1,
    players: [
      { seat_position: 3, nickname: 'alice', points: 490, bet_amount: 10, status: 'active' },
      { seat_position: 5, nickname: 'bob', points: 680, bet_amount: 20, status: 'active' },
    ],
    your_hole_cards: [
      { rank: 'A', suit: 'h' },
      { rank: 'K', suit: 's' },
    ],
    free_entry_vote: null,
    ...over,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  resetRoom()
  setMe('alice')
})

describe('桌内补码', () => {
  beforeEach(() => {
    setConnection('open')
    applyServerMessage(snapshot({ hand_id: 'hand-1', buy_in_min: 100, buy_in_max: 500 }))
  })

  it('仅按实时剩余筹码和全桌最高筹码限制，发出后本手下注不受影响', () => {
    const quote = topUpQuote(getRoomState())!
    expect(quote).toMatchObject({ points: 490, highest: 680, limit: 190 })
    for (const invalid of [-1, 0, 1.5, 191, Infinity, NaN]) expect(submitTopUp(quote, invalid)).toBe(false)
    expect(submitTopUp(quote, 190)).toBe(true)
    expect(submitTopUp(quote, 100)).toBe(false)
    expect(send).toHaveBeenCalledTimes(1)
    expect(send).toHaveBeenCalledWith({
      type: 'buy_in', seat: 3, expected_points: 490, amount: 190, after_hand_id: 'hand-1', top_up_version: 0,
    })
    expect(myPlayer()?.points).toBe(490)
    expect(getRoomState().actionPending).toBe(false)
    applyServerMessage({ type: 'top_up_status', status: 'scheduled', hand_id: 'hand-1', version: 1, amount: 190, requested: 190, reason: '' })
    expect(getRoomState().buyInPending).toBe(false)
    expect(getRoomState().topUp?.amount).toBe(190)
    expect(submitTopUp(quote, 120)).toBe(false)
    expect(submitTopUp(topUpQuote(getRoomState())!, 120)).toBe(true)
    applyServerMessage({ type: 'error', code: 'STALE_STACK', rejected_buy_in: true })
    expect(getRoomState().topUp?.amount).toBe(190)
    expect(myPlayer()?.points).toBe(490)
  })

  it('全下后重连不能当空座买入，恢复预约后可取消，旧版本回执不覆盖新状态', () => {
    const original = topUpQuote(getRoomState())!
    setConnection('reconnecting')
    setConnection('open')
    expect(submitTopUp(original, 100)).toBe(false)
    const { seats, players } = snapshot()
    applyServerMessage(snapshot({
      hand_id: 'hand-1', top_up_amount: 120, top_up_version: 3,
      seats: [{ ...seats[0], points: 0 }, seats[1]],
      players: [{ ...players[0], points: 0, status: 'allin' }, players[1]],
    }))
    buyIn(3, 100)
    expect(send).not.toHaveBeenCalled()
    const quote = topUpQuote(getRoomState())!
    expect(quote.reservation.amount).toBe(120)
    expect(submitTopUp(quote, 0)).toBe(true)
    expect(send).toHaveBeenCalledWith({
      type: 'buy_in', seat: 3, amount: 0, expected_points: 0, after_hand_id: 'hand-1', top_up_version: 3,
    })
    applyServerMessage({ type: 'top_up_status', status: 'cancelled', hand_id: 'hand-1', version: 4, amount: 0, requested: 120, reason: '' })
    applyServerMessage({ type: 'top_up_status', status: 'scheduled', hand_id: 'hand-1', version: 3, amount: 120, requested: 120, reason: '' })
    expect(getRoomState().topUp).toMatchObject({ amount: 0, version: 4 })
    expect(getRoomState().topUpResult?.status).toBe('cancelled')
  })

  it('手尾以新桌筹为准，过期预约不能变成即时扣款，旧手结果不覆盖新手预约', () => {
    const quote = topUpQuote(getRoomState())!
    applyServerMessage({ type: 'hand_ended', winnings: [], refunds: [], stacks: [
      { nickname: 'alice', seat_position: 3, points: 550 }, { nickname: 'bob', seat_position: 5, points: 650 },
    ] })
    expect(submitTopUp(quote, 50)).toBe(false)
    const next = topUpQuote(getRoomState())!
    expect(next).toMatchObject({ handId: null, highest: 650, points: 550, limit: 100 })
    expect(submitTopUp(next, 101)).toBe(false)
    expect(submitTopUp(next, 100)).toBe(true)
    expect(send).toHaveBeenCalledWith({ type: 'buy_in', seat: 3, amount: 100, expected_points: 550 })
    applyServerMessage({ type: 'player_bought_in', nickname: 'alice', seat_position: 3, amount: 100, seat_points: 650 })
    expect(topUpQuote(getRoomState())!.limit).toBe(0)
    applyServerMessage(snapshot({ hand_id: 'hand-2', top_up_amount: 10, top_up_version: 1 }))
    applyServerMessage({ type: 'top_up_status', status: 'applied', hand_id: 'hand-1', version: 1, amount: 50, requested: 120, reason: '' })
    expect(getRoomState().topUp).toMatchObject({ handId: 'hand-2', amount: 10 })
    expect(getRoomState().topUpResult).toBeNull()
  })

  it('未参与本手的席位也计入全桌最高，观战者和局中等牌者不能预约', () => {
    const seats = [...snapshot().seats, { nickname: 'carol', points: 12000, seat_position: 6, status: 'sitting_out' as const, new_here: false }]
    applyServerMessage(snapshot({ hand_id: 'hand-1', seats }))
    expect(topUpQuote(getRoomState())).toMatchObject({ highest: 12000, limit: 11510 })
    setMe('carol')
    expect(topUpQuote(getRoomState())).toBeNull()
    setMe('watcher')
    expect(topUpQuote(getRoomState())).toBeNull()
  })

  it('结算时预约部分到账，面板显示实际金额，桌筹只跟随服务器广播更新一次', () => {
    applyServerMessage(snapshot({ hand_id: 'hand-1', top_up_amount: 190, top_up_version: 1 }))
    applyServerMessage({ type: 'hand_ended', winnings: [], refunds: [], stacks: [
      { nickname: 'alice', seat_position: 3, points: 550 }, { nickname: 'bob', seat_position: 5, points: 650 },
    ] })
    expect(topUpQuote(getRoomState())?.reservation.amount).toBe(0)
    applyServerMessage({ type: 'player_bought_in', nickname: 'alice', seat_position: 3, amount: 100, seat_points: 650 })
    applyServerMessage({ type: 'top_up_status', status: 'applied', hand_id: 'hand-1', version: 1, amount: 100, requested: 190, reason: '' })
    expect(mySeat()?.points).toBe(650)
    expect(getRoomState().topUpResult).toMatchObject({ status: 'applied', amount: 100, requested: 190 })
  })
})

it('入座只允许房间内的整数座位，最大座位号为 9', () => {
  applyServerMessage(snapshot())
  for (const index of [-1, 0.5, 9, NaN]) sitDown(index, false)
  expect(send).not.toHaveBeenCalled()
  sitDown(8, false)
  expect(send).toHaveBeenCalledWith({ type: 'sit_down', seat: 8, wait_for_big_blind: false })
  applyServerMessage(snapshot({ max_seats: 6 }))
  sitDown(6, false)
  expect(send).toHaveBeenCalledTimes(1)
})

it('房间表情只发 ID，收到服务端广播后才在对应座位展示', () => {
  applyServerMessage(snapshot())
  sendEmote('poker-face')
  expect(send).toHaveBeenCalledWith({ type: 'send_emote', emote: 'poker-face' })
  expect(getRoomState().emotes).toEqual({})
  applyServerMessage({ type: 'emote_shown', nickname: 'alice', emote: 'poker-face' })
  expect(getRoomState().emotes.alice.id).toBe('poker-face')
  const old = getRoomState()
  for (const type of ['chat_message', 'room_chat_history']) {
    applyServerMessage({ type, text: 'legacy', messages: [] } as unknown as Parameters<typeof applyServerMessage>[0])
  }
  expect(getRoomState()).toBe(old)
  expect(getRoomState()).not.toHaveProperty('chat')
})

describe('暂离确认', () => {
  it('请求、确认和生效分开，重复点击只发一次，本手仍然能正常行动', () => {
    setConnection('open')
    applyServerMessage(snapshot({ acting_position: 0 }))
    setSittingOut(true, 3)
    setSittingOut(true, 3)
    expect(send).toHaveBeenCalledTimes(1)
    expect(send).toHaveBeenCalledWith({ type: 'set_user_status', status: 'sitting_out', seat: 3 })
    expect(getRoomState().sitOutRequest).toBe('sent')
    applyServerMessage({ type: 'user_status_changed', nickname: 'bob', status: 'playing', seat_position: 5, new_here: false })
    expect(getRoomState().sitOutRequest).toBe('sent')
    applyServerMessage({ type: 'user_status_changed', nickname: 'alice', status: 'playing', seat_position: 3, new_here: false, sitting_out_next: true })
    setSittingOut(true, 3)
    expect(send).toHaveBeenCalledTimes(1)
    expect(getRoomState()).toMatchObject({ sittingOutNext: true, sitOutRequest: null })
    expect(mySeat()?.status).toBe('playing')
    playerAction('turn-1', 'fold')
    expect(send).toHaveBeenCalledWith({ type: 'player_action', turn_id: 'turn-1', action: 'fold' })
    applyServerMessage({ type: 'hand_ended', winnings: [], refunds: [], stacks: [] })
    applyServerMessage({ type: 'user_status_changed', nickname: 'alice', status: 'sitting_out', seat_position: 3, new_here: false })
    expect(getRoomState().sitOutRequest).toBeNull()
    expect(mySeat()?.status).toBe('sitting_out')
    setSittingOut(false, 3)
    expect(send).toHaveBeenLastCalledWith({ type: 'set_user_status', seat: 3, status: 'sitting_in' })
    expect(getRoomState().sitOutRequest).toBe('returning')
    applyServerMessage({ type: 'user_status_changed', nickname: 'alice', status: 'sitting_in', seat_position: 3, new_here: false })
    expect(getRoomState().sitOutRequest).toBeNull()
  })

  it('当手取消暂离，拒绝时保留预约，确认后仍能在原回合行动', () => {
    setConnection('open')
    applyServerMessage(snapshot({ acting_position: 0, sitting_out_next: true }))
    setSittingOut(false, 3)
    setSittingOut(false, 3)
    expect(send).toHaveBeenCalledTimes(1)
    expect(send).toHaveBeenCalledWith({ type: 'set_user_status', seat: 3, status: 'sitting_in', cancel_sit_out: true })
    expect(getRoomState()).toMatchObject({ sitOutRequest: 'cancelling', sittingOutNext: true })
    applyServerMessage({ type: 'error', code: 'INVALID_STATUS_TRANSITION', rejected_sit_out: true })
    expect(getRoomState()).toMatchObject({ sitOutRequest: null, sittingOutNext: true })
    setSittingOut(false, 3)
    applyServerMessage({ type: 'user_status_changed', nickname: 'alice', status: 'playing', seat_position: 3, new_here: false, sitting_out_next: false })
    expect(getRoomState()).toMatchObject({ sitOutRequest: null, sittingOutNext: false, turnId: 'turn-1' })
    expect(mySeat()?.status).toBe('playing')
    expect(isMyTurn(getRoomState())).toBe(true)
    setSittingOut(false, 3)
    expect(send).toHaveBeenCalledTimes(2)
  })

  it('取消请求在途时恰好结算，等回桌确认后再允许操作', () => {
    setConnection('open')
    applyServerMessage(snapshot({ sitting_out_next: true }))
    setSittingOut(false, 3)
    applyServerMessage({ type: 'hand_ended', winnings: [], refunds: [], stacks: [] })
    const seat = { type: 'user_status_changed' as const, nickname: 'alice', seat_position: 3, new_here: false }
    applyServerMessage({ ...seat, status: 'sitting_out' })
    expect(getRoomState()).toMatchObject({ sitOutRequest: 'cancelling', sittingOutNext: false })
    setSittingOut(false, 3)
    expect(send).toHaveBeenCalledTimes(1)
    applyServerMessage({ ...seat, status: 'sitting_in' })
    expect(mySeat()?.status).toBe('sitting_in')
    expect(getRoomState().sitOutRequest).toBeNull()
  })

  it('发送失败和服务器拒绝可重试，其他错误不丢确认，重连听从快照', () => {
    setConnection('open')
    applyServerMessage(snapshot())
    vi.mocked(send).mockImplementationOnce(() => { throw new Error('closed') })
    setSittingOut(true, 3)
    expect(getRoomState().sitOutRequest).toBe('failed')
    setSittingOut(true, 3)
    applyServerMessage({ type: 'error', code: 'NOT_YOUR_TURN' })
    expect(getRoomState().sitOutRequest).toBe('sent')
    applyServerMessage({ type: 'error', code: 'INVALID_STATUS_TRANSITION', rejected_sit_out: true })
    expect(getRoomState().sitOutRequest).toBeNull()
    setSittingOut(true, 3)
    setConnection('closed')
    expect(getRoomState().sitOutRequest).toBeNull()
    setSittingOut(true, 3)
    expect(send).toHaveBeenCalledTimes(3)
    setConnection('open')
    applyServerMessage(snapshot({ sitting_out_next: true }))
    expect(getRoomState()).toMatchObject({ sittingOutNext: true, sitOutRequest: null })
    applyServerMessage(snapshot())
    expect(getRoomState()).toMatchObject({ sittingOutNext: false, sitOutRequest: null })
  })
})

describe('牌桌主持与准备', () => {
  it('暂停只影响下一手，主持权移交和重连不丢失，恢复后保留原准备与房规', () => {
    setConnection('open')
    applyServerMessage(snapshot({ acting_position: 0, config_version: 2 }))
    setTablePaused(true)
    setTablePaused(true)
    expect(send).toHaveBeenCalledTimes(1)
    expect(send).toHaveBeenCalledWith({ type: 'set_paused', paused: true })
    expect(getRoomState()).toMatchObject({ paused: false, pausePending: true })
    applyServerMessage({ type: 'table_pause_changed', paused: true })
    expect(getRoomState()).toMatchObject({ paused: true, pausePending: false, configVersion: 2, turnId: 'turn-1' })
    expect(isMyTurn(getRoomState())).toBe(true)
    applyServerMessage({ type: 'host_changed', host: 'bob' })
    setTablePaused(false)
    expect(send).toHaveBeenCalledTimes(1)
    applyServerMessage(snapshot({
      paused: true, hand_status: null, room_status: 'pending_start', turn_id: null,
      auto_next: false, config_version: 2,
      seats: snapshot().seats.map(s => ({ ...s, status: 'ready_to_play' })),
    }))
    expect(canStartHand(getRoomState())).toBe(false)
    startHand(3)
    voteNextHand()
    extendNextHand()
    expect(send).toHaveBeenCalledTimes(1)
    setTablePaused(false)
    expect(send).toHaveBeenCalledWith({ type: 'set_paused', paused: false })
    applyServerMessage({ type: 'table_pause_changed', paused: false })
    expect(canStartHand(getRoomState())).toBe(true)
    expect(getRoomState()).toMatchObject({ configVersion: 2, autoNext: false, requireManualStart: false })
  })

  it('取消正在走的倒计时，暂停期间忽略旧倒计时', () => {
    applyServerMessage(snapshot({ hand_status: null, room_status: 'pending_start' }))
    const countdown = { type: 'next_hand_countdown' as const, active: true, remaining_ms: 8000, votes: [], eligible: ['alice', 'bob'] }
    applyServerMessage(countdown)
    expect(getRoomState().nextHand).not.toBeNull()
    applyServerMessage({ type: 'table_pause_changed', paused: true })
    expect(getRoomState().nextHand).toBeNull()
    applyServerMessage(countdown)
    expect(getRoomState().nextHand).toBeNull()
  })

  it('移交等待服务器确认，重连后以快照为准', () => {
    applyServerMessage(snapshot())
    transferHost('carol')
    expect(send).toHaveBeenCalledWith({ type: 'transfer_host', target: 'carol' })
    expect(getRoomState().host).toBe('alice')
    applyServerMessage({ type: 'host_changed', host: 'carol' })
    expect(getRoomState().host).toBe('carol')
    applyServerMessage(snapshot({ host: 'bob', config_version: 2, require_manual_start: true }))
    expect(getRoomState()).toMatchObject({ host: 'bob', configVersion: 2, requireManualStart: true })
  })

  it('全员指在线且有筹码的参局玩家，改规则后旧准备和倒计时失效', () => {
    setConnection('open')
    applyServerMessage(snapshot({
      hand_status: null, room_status: 'pending_start', turn_id: null, acting_position: null,
      seats: [
        { seat_position: 0, nickname: 'alice', status: 'ready_to_play', points: 500, new_here: false },
        { seat_position: 1, nickname: 'bob', status: 'sitting_in', points: 500, new_here: false },
        { seat_position: 2, nickname: 'c', status: 'offline', points: 500, new_here: false },
        { seat_position: 3, nickname: 'd', status: 'sitting_out', points: 500, new_here: false },
        { seat_position: 4, nickname: 'e', status: 'sitting_in', points: 0, new_here: true },
      ],
    }))
    expect(canStartHand(getRoomState())).toBe(false)
    applyServerMessage({ type: 'user_status_changed', nickname: 'bob', status: 'ready_to_play', seat_position: 1, new_here: false })
    expect(canStartHand(getRoomState())).toBe(true)
    applyServerMessage({ type: 'next_hand_countdown', active: true, remaining_ms: 1000, votes: [], eligible: ['alice', 'bob'] })
    expect(canStartHand(getRoomState())).toBe(false)
    applyServerMessage({ type: 'room_config_changed', config_version: 1, small_blind: 20, big_blind: 40, buy_in: 1000 })
    expect(getRoomState()).toMatchObject({ configVersion: 1, requireManualStart: true, nextHand: null })
    expect(getRoomState().seats.map(s => s.status)).toEqual(['sitting_in', 'sitting_in', 'offline', 'sitting_out', 'sitting_in'])
    setReady(true, 0, getRoomState().configVersion)
    expect(send).toHaveBeenCalledWith({ type: 'set_user_status', seat: 0, status: 'ready_to_play', config_version: 1 })
  })
})

describe('回合与确认', () => {
  it('双击只发一次，换街要等公共牌到达，旧回调不能作用在下一回合', () => {
    setConnection('open')
    applyServerMessage(snapshot({ acting_position: 0 }))
    playerAction('turn-1', 'check')
    playerAction('turn-1', 'check')
    expect(send).toHaveBeenCalledTimes(1)
    expect(send).toHaveBeenCalledWith({ type: 'player_action', turn_id: 'turn-1', action: 'check' })
    expect(getRoomState().actionPending).toBe(true)
    applyServerMessage({ type: 'error', code: 'ILLEGAL_ACTION', rejected_turn_id: 'stale' })
    expect(getRoomState().actionPending).toBe(true)
    applyServerMessage({
      type: 'player_acted', hand_status: 'flop', turn_id: 'turn-2', nickname: 'alice', seat_position: 3,
      action: 'check', points: 490, bet_amount: 20, last_bet: 0, min_raise_to: 20, status: 'active',
      pot: 40, acting_position: 0,
    })
    expect(getRoomState().actionPending).toBe(true)
    playerAction('turn-2', 'check')
    expect(send).toHaveBeenCalledTimes(1)
    applyServerMessage({
      type: 'hand_status_changed', status: 'flop', players: getRoomState().players, board: [],
      last_bet: 0, min_raise_to: 20,
    })
    expect(getRoomState().actionPending).toBe(false)
    playerAction('turn-1', 'check')
    expect(send).toHaveBeenCalledTimes(1)
    playerAction('turn-2', 'bet', 100)
    expect(send).toHaveBeenCalledTimes(2)
    applyServerMessage({ type: 'error', code: 'ILLEGAL_ACTION', rejected_turn_id: 'turn-2' })
    expect(getRoomState().actionPending).toBe(false)
    setConnection('reconnecting')
    setConnection('open')
    playerAction('turn-2', 'check')
    expect(send).toHaveBeenCalledTimes(2)
  })

  it('重复买入只发一次，其他玩家的回执不能解锁', () => {
    setConnection('open')
    applyServerMessage(snapshot({
      players: [],
      seats: [{ nickname: 'alice', seat_position: 3, points: 0, status: 'sitting_in', new_here: true }],
    }))
    buyIn(3, 1000)
    buyIn(3, 1000)
    expect(send).toHaveBeenCalledTimes(1)
    expect(send).toHaveBeenCalledWith({ type: 'buy_in', seat: 3, amount: 1000, expected_points: 0 })
    applyServerMessage({ type: 'player_bought_in', nickname: 'bob', seat_position: 5, amount: 10, seat_points: 10 })
    expect(getRoomState().buyInPending).toBe(true)
    applyServerMessage({ type: 'error', code: 'INSUFFICIENT_POINTS', rejected_buy_in: true })
    expect(getRoomState().buyInPending).toBe(false)
    buyIn(3, 500)
    expect(send).toHaveBeenCalledTimes(2)
    applyServerMessage({ type: 'player_bought_in', nickname: 'alice', seat_position: 3, amount: 500, seat_points: 500 })
    expect(getRoomState().buyInPending).toBe(false)
  })

  it('重连按剩余时间恢复四个时钟，0 也必须保留', () => {
    const clock = vi.spyOn(Date, 'now').mockReturnValue(100_000)
    try {
      applyServerMessage(snapshot({ remaining_ms: 3000, action_timeout: 45 }))
      expect(getRoomState().turnStartedAt).toBe(58_000)
      applyServerMessage(snapshot({
        turn_id: null, acting_position: null, remaining_ms: 0,
        rit: { agreed: [], players: ['alice', 'bob'], timeout_s: 12 },
      }))
      expect(getRoomState().rit?.startedAt).toBe(88_000)
      expect(getRoomState().turnStartedAt).toBeNull()
      applyServerMessage(snapshot({
        hand_status: null, acting_position: null, turn_id: null, bust_remaining_ms: 5000, bust_adding: true,
        next_hand: { type: 'next_hand_countdown', active: true, remaining_ms: 1500, votes: [], eligible: ['bob'] },
      }))
      expect(getRoomState().nextHand?.deadline).toBe(101_500)
      expect(getRoomState().bustPrompt).toEqual({ deadline: 105_000, adding: true })
      applyServerMessage(snapshot())
      expect(getRoomState().nextHand).toBeNull()
      expect(getRoomState().bustPrompt).toBeNull()
    } finally {
      clock.mockRestore()
    }
  })
})

describe('StateSnapshot', () => {
  it('大厅先收到留座快照，等待本人身份后提示，暂离回桌不自动发准备命令', () => {
    resetRoom()
    connectLobby(vi.fn())
    const { onMessage } = vi.mocked(connect).mock.calls[0][0]
    onMessage(snapshot({ room: 'original' }))
    expect(retainedSeat(getRoomState())).toBeNull()
    setMe('alice')
    expect(retainedSeat(getRoomState())).toEqual({ room: 'original', number: 4, activeHand: true, sittingOut: false })
    onMessage(snapshot({
      room: 'original', hand_status: null, your_hole_cards: null,
      seats: [{ seat_position: 3, nickname: 'alice', status: 'sitting_out', points: 300, new_here: false }],
    }))
    expect(retainedSeat(getRoomState())).toEqual({ room: 'original', number: 4, activeHand: false, sittingOut: true })
    onMessage(snapshot({ seats: [], watchers: ['alice'], your_hole_cards: null }))
    expect(retainedSeat(getRoomState())).toBeNull()
    expect(send).not.toHaveBeenCalled()
  })

  it('整份替换,不与旧状态合并', () => {
    applyServerMessage(snapshot())
    applyServerMessage(snapshot({ seats: [], players: [], watchers: [], pot: 0, your_hole_cards: null }))
    const s = getRoomState()
    expect(s.seats).toEqual([])
    expect(s.players).toEqual([])
    expect(s.pot).toBe(0)
    expect(s.yourHoleCards).toBeNull()
  })

  it('本街需跟额由各家 bet_amount 的最大值还原(快照不带 last_bet)', () => {
    applyServerMessage(snapshot())
    expect(getRoomState().lastBet).toBe(20)
  })

  it('认得出自己的座位、自己的 Player 和是否轮到自己', () => {
    applyServerMessage(snapshot())
    expect(mySeat()?.nickname).toBe('alice')
    expect(myPlayer()?.seat_position).toBe(3)
    expect(isMyTurn()).toBe(false) // acting_position=1 是 players[1]=bob

    applyServerMessage(snapshot({ acting_position: 0 })) // players[0]=alice
    expect(isMyTurn()).toBe(true)
    expect(actingPlayer()?.nickname).toBe('alice')
  })
})

describe('街道推进', () => {
  it('本街下注态照服务器给的填,不动累计底池', () => {
    applyServerMessage(snapshot())
    applyServerMessage({
      type: 'hand_status_changed',
      status: 'flop',
      board: [
        { rank: '2', suit: 'c' },
        { rank: '7', suit: 'd' },
        { rank: 'T', suit: 'h' },
      ],
      last_bet: 0,
      min_raise_to: 20,
      players: [
        { seat_position: 3, nickname: 'alice', points: 490, bet_amount: 0, status: 'active' },
        { seat_position: 5, nickname: 'bob', points: 680, bet_amount: 0, status: 'active' },
      ],
    })
    const s = getRoomState()
    expect(s.handStatus).toBe('flop')
    expect(s.board).toHaveLength(3)
    expect(s.lastBet).toBe(0)
    expect(s.players.every((p) => p.bet_amount === 0)).toBe(true)
    expect(s.pot).toBe(30) // 底池是累计的,街道推进不清
  })

  it('开局那条 PRE_FLOP 不许把盲注清掉', () => {
    // 服务端在 HandStarted 之后紧跟一条 status=PRE_FLOP 的 hand_status_changed。此前前端把它
    // 当「换街」处理、把 lastBet 和各家 bet_amount 一律清零,于是整轮 preflop 的 Call 都发成
    // bet(0),被 ILLEGAL_ACTION 拒(0087 在浏览器里抓到)。现在一律照服务器给的填。
    applyServerMessage(snapshot())
    applyServerMessage({
      type: 'hand_status_changed',
      status: 'pre_flop',
      board: [],
      last_bet: 20,
      min_raise_to: 40,
      players: [
        { seat_position: 3, nickname: 'alice', points: 490, bet_amount: 10, status: 'active' },
        { seat_position: 5, nickname: 'bob', points: 680, bet_amount: 20, status: 'active' },
      ],
    })
    const s = getRoomState()
    expect(s.lastBet).toBe(20)
    expect(s.players.map((p) => p.bet_amount)).toEqual([10, 20])
  })
})

describe('加注下限与免盲投票投影(0088)', () => {
  it('下限一律用服务器给的数,不自己套公式', () => {
    applyServerMessage(snapshot({ last_bet: 20, min_raise_to: 60 }))
    // 60 不等于 lastBet + bigBlind(40),也不等于 callAmount*2 —— 正是前端旧式子会算错的那种局面
    expect(getRoomState().minRaiseTo).toBe(60)
    applyServerMessage({
      type: 'player_acted', hand_status: 'pre_flop', turn_id: 'turn-2',
      seat_position: 5,
      nickname: 'bob',
      action: 'bet',
      bet_amount: 60,
      points: 640,
      status: 'active',
      last_bet: 60,
      min_raise_to: 100,
      pot: 70,
      acting_position: 0,
    })
    expect(getRoomState().minRaiseTo).toBe(100)
  })

  it('快照带着进行中的免盲投票,重连之后面板还在(BUG-9)', () => {
    applyServerMessage(
      snapshot({
        free_entry_vote: { candidates: ['dave'], voters: ['alice', 'bob'], approvals: ['alice'] },
      }),
    )
    expect(getRoomState().freeEntryVote).toEqual({
      candidates: ['dave'],
      voters: ['alice', 'bob'],
      approvals: ['alice'],
    })
  })

  it('投票终结要把结果留下来,不是把面板一关了事(0089)', () => {
    applyServerMessage({
      type: 'free_entry_vote_updated',
      candidates: ['dave'],
      voters: ['alice'],
      approvals: [],
    })
    applyServerMessage({ type: 'free_entry_vote_closed', passed: true, waived: ['dave'] })
    expect(getRoomState().freeEntryVote).toBeNull()
    expect(getRoomState().lastVoteResult).toEqual({ passed: true, waived: ['dave'] })
  })

  it('没有投票进行时快照把面板清掉,不留上一轮的残影', () => {
    applyServerMessage({
      type: 'free_entry_vote_updated',
      candidates: ['dave'],
      voters: ['alice'],
      approvals: [],
    })
    expect(getRoomState().freeEntryVote).not.toBeNull()
    applyServerMessage(snapshot())
    expect(getRoomState().freeEntryVote).toBeNull()
  })
})

describe('PlayerActed', () => {
  it('只更新该座位,其余座位不动', () => {
    applyServerMessage(snapshot())
    applyServerMessage({
      type: 'player_acted', hand_status: 'pre_flop', turn_id: 'turn-2',
      seat_position: 5,
      nickname: 'bob',
      action: 'bet',
      bet_amount: 60,
      points: 640,
      status: 'active',
      last_bet: 60,
      min_raise_to: 100,
      pot: 70,
      acting_position: 0,
    })
    const s = getRoomState()
    expect(s.players.find((p) => p.seat_position === 5)).toMatchObject({ bet_amount: 60, points: 640 })
    expect(s.players.find((p) => p.seat_position === 3)).toMatchObject({ bet_amount: 10, points: 490 })
    expect(s.lastBet).toBe(60)
    expect(s.pot).toBe(70)
    expect(isMyTurn()).toBe(true)
  })
})

describe('隐私', () => {
  it('摊牌前只有自己的底牌', () => {
    applyServerMessage(snapshot())
    expect(getRoomState().yourHoleCards).not.toBeNull()
    expect(getRoomState().reveals).toEqual([])
  })

  it('旧版摊牌没有指定首亮者时直接显示已公开的牌', () => {
    applyServerMessage(snapshot())
    applyServerMessage({
      type: 'hand_show_down',
      board: [],
      reveals: [
        {
          seat_position: 5,
          nickname: 'bob',
          hole_cards: [
            { rank: 'Q', suit: 'c' },
            { rank: 'J', suit: 'c' },
          ],
        },
      ],
    })
    const s = getRoomState()
    expect(s.handStatus).toBe('showdown')
    expect(s.reveals).toHaveLength(1)
    expect(s.firstToShow).toBeNull()
    expect(s.actingPosition).toBeNull() // 摊牌后没人该行动
  })

  it('普通摊牌的 7-2 领奖消息不会让第二个亮牌者提前翻开另一张', () => {
    applyServerMessage(snapshot())
    const seven = { rank: '7', suit: 'c' } as const
    const two = { rank: '2', suit: 'd' } as const
    applyServerMessage({ type: 'cards_shown', nickname: 'bob', left: seven, right: null })
    applyServerMessage({
      type: 'hand_show_down', board: [], first_to_show: 'alice',
      reveals: [
        { seat_position: 3, nickname: 'alice', hole_cards: [{ rank: 'Q', suit: 'c' }, { rank: 'J', suit: 'c' }] },
        { seat_position: 5, nickname: 'bob', hole_cards: [seven, two] },
      ],
    })
    applyServerMessage({
      type: 'seven_deuce_bounty', nickname: 'bob', hole_cards: [seven, two],
      per_player: 4, payers: [{ nickname: 'alice', amount: 4 }], total: 4,
    })
    const s = getRoomState()
    expect(s.firstToShow).toBe('alice')
    expect(s.shownCards.bob).toEqual([seven, null])
    expect(s.reveals[1].hole_cards).toEqual([seven, two])
  })

  it('新一手开始必须清掉上一手的亮牌,否则上一手对手的底牌会一直挂在新牌局上', () => {
    // 这条从 0105 起是**隐私红线**,不再只是整洁性:在那之前 reveals 根本没渲染过任何东西,
    // 漏清也看不出来;0105 让它上了屏并且跨过 hand_ended 继续显示(结算展示期),于是
    // 「hand_started 清 reveals」成了唯一挡住「整局新牌里对手底牌朝上」的东西。
    applyServerMessage(snapshot())
    applyServerMessage({
      type: 'hand_show_down',
      first_to_show: 'bob',
      board: [],
      reveals: [
        {
          seat_position: 5,
          nickname: 'bob',
          hole_cards: [
            { rank: 'Q', suit: 'c' },
            { rank: 'J', suit: 'c' },
          ],
        },
      ],
    })
    applyServerMessage({ type: 'hand_ended', winnings: [], refunds: [], stacks: [] })
    expect(getRoomState().reveals).toHaveLength(1) // 结算展示期:牌还留着
    expect(getRoomState().firstToShow).toBe('bob')

    applyServerMessage({
      type: 'hand_started', turn_id: 'turn-1',
      hand_seq: 4,
      button_position: 0,
      small_blind: 10,
      big_blind: 20,
      players: [],
      acting_position: null,
      pot: 30,
      last_bet: 20,
      min_raise_to: 40,
    })
    expect(getRoomState().reveals).toEqual([]) // 新一手:必须清干净
    expect(getRoomState().firstToShow).toBeNull()
  })

  it('重连拿到的快照也清亮牌:服务器不保存已结束手牌的摊牌,前端不许自己留一份', () => {
    applyServerMessage(snapshot())
    applyServerMessage({
      type: 'hand_show_down',
      first_to_show: 'bob',
      board: [],
      reveals: [
        {
          seat_position: 5,
          nickname: 'bob',
          hole_cards: [
            { rank: 'Q', suit: 'c' },
            { rank: 'J', suit: 'c' },
          ],
        },
      ],
    })
    expect(getRoomState().firstToShow).toBe('bob')
    applyServerMessage(snapshot())
    expect(getRoomState().reveals).toEqual([])
    expect(getRoomState().firstToShow).toBeNull()
  })
})

describe('手牌结束', () => {
  it('回到等待开局,清掉行动者', () => {
    applyServerMessage(snapshot())
    applyServerMessage({
      type: 'hand_ended',
      winnings: [{ nickname: 'alice', amount: 70 }],
      refunds: [],
      stacks: [],
    })
    const s = getRoomState()
    expect(s.handStatus).toBeNull()
    expect(s.roomStatus).toBe('pending_start')
    expect(s.actingPosition).toBeNull()
    expect(s.lastResult?.winnings[0].amount).toBe(70)
  })
})

describe('错误', () => {
  it('记下服务器回的 code 供界面提示', () => {
    applyServerMessage({ type: 'error', code: 'NOT_YOUR_TURN' })
    expect(getRoomState().lastError?.code).toBe('NOT_YOUR_TURN')
  })
})

describe('进房时的「上次会话残留」', () => {
  // 上次在座断线的用户,后端保留了他的座位。新连接走重连路径,服务器先发旧房间的快照,
  // 随后 join_room 会被 ALREADY_IN_ROOM 拒。两种迹象都要触发「先退再进」。
  it('收到别的房间的快照 → 恢复', () => {
    expect(decideJoinMessage(snapshot({ room: 'old' }), 'new', false)).toEqual({ kind: 'recover' })
  })

  it('收到 ALREADY_IN_ROOM → 恢复', () => {
    expect(decideJoinMessage({ type: 'error', code: 'ALREADY_IN_ROOM' }, 'new', false)).toEqual({
      kind: 'recover',
    })
  })

  it('恢复只做一次,之后丢弃,不反复重试转圈', () => {
    expect(decideJoinMessage(snapshot({ room: 'old' }), 'new', true)).toEqual({ kind: 'ignore' })
    expect(decideJoinMessage({ type: 'error', code: 'ALREADY_IN_ROOM' }, 'new', true)).toEqual({
      kind: 'ignore',
    })
  })

  it('目标房间的快照与其它错误照常处理', () => {
    expect(decideJoinMessage(snapshot({ room: 'new' }), 'new', false)).toEqual({ kind: 'apply' })
    expect(decideJoinMessage({ type: 'error', code: 'NOT_YOUR_TURN' }, 'new', false)).toEqual({
      kind: 'apply',
    })
  })

  // 断线重连回**同一个**房间时,服务器已经把我放回原房、私发了本房快照,随后才拒掉我们那条
  // 每次 open 都发的 join_room。此时的 ALREADY_IN_ROOM 是预料之中的回答,不是「挂在别处」——
  // 当成残留去「先退再进」,等于每次重连都把自己从座位上退下来(0087 在浏览器里实测到)。
  it('已经收到目标房快照后再收 ALREADY_IN_ROOM → 咽掉,不许当成残留', () => {
    expect(decideJoinMessage({ type: 'error', code: 'ALREADY_IN_ROOM' }, 'new', false, 'new')).toEqual({
      kind: 'ignore',
    })
  })

  it('快照说我在别的房 → ALREADY_IN_ROOM 仍然是残留,照旧先退再进', () => {
    expect(decideJoinMessage({ type: 'error', code: 'ALREADY_IN_ROOM' }, 'new', false, 'old')).toEqual({
      kind: 'recover',
    })
  })
})

describe('UserStatusChanged 的三种情形', () => {
  // 后端用同一条事件表达入座 / 在座内变状态 / 起身。只处理其中一种会静默吞掉另外两种——
  // 最初只做了「在已有座位里改状态」,于是观战者点入座后界面毫无反应(0080 由浏览器测试发现)。
  it('观战 → 入座:seats 里没有这个人时要新增一条', () => {
    applyServerMessage(snapshot({ seats: [], players: [], watchers: ['alice'] }))
    applyServerMessage({ type: 'user_status_changed', nickname: 'alice', status: 'sitting_in', seat_position: 2, new_here: true })
    const s = getRoomState()
    expect(s.seats).toHaveLength(1)
    expect(s.seats[0]).toMatchObject({ nickname: 'alice', seat_position: 2, status: 'sitting_in' })
    expect(s.watchers).not.toContain('alice') // 已经不是观战者了
    expect(mySeat()?.seat_position).toBe(2)
  })

  it('在座内变状态:就地改,不新增', () => {
    applyServerMessage(snapshot())
    applyServerMessage({ type: 'user_status_changed', nickname: 'alice', status: 'ready_to_play', seat_position: 3, new_here: false })
    const s = getRoomState()
    expect(s.seats).toHaveLength(2)
    expect(s.seats.find((x) => x.nickname === 'alice')?.status).toBe('ready_to_play')
  })

  it('new_here 照抄服务器,不本地猜(0084)', () => {
    // 0084 之前这里硬写 new_here: true,是前端替服务器裁定规则(破前端不变量 1),
    // 而且打完一手就过期——服务端在 _start_hand 末尾重标 new_here 时以前不发任何事件。
    applyServerMessage(snapshot({ seats: [], players: [], watchers: ['alice'] }))
    applyServerMessage({ type: 'user_status_changed', nickname: 'alice', status: 'sitting_in', seat_position: 2, new_here: false })
    expect(getRoomState().seats[0].new_here).toBe(false) // 猜 true 的实现在这里必红

    // 开局重标:服务器说他又欠一个入局盲了,本地那份要跟着变
    applyServerMessage({ type: 'user_status_changed', nickname: 'alice', status: 'sitting_out', seat_position: 2, new_here: true })
    expect(getRoomState().seats[0].new_here).toBe(true)
  })

  it('起身:seat_position 为 null,要从 seats 移除并回到观战', () => {
    applyServerMessage(snapshot())
    applyServerMessage({ type: 'user_status_changed', nickname: 'alice', status: 'watching', seat_position: null, new_here: null })
    const s = getRoomState()
    expect(s.seats.map((x) => x.nickname)).toEqual(['bob'])
    expect(s.watchers).toContain('alice')
    expect(mySeat()).toBeNull()
  })
})

describe('结算面板的生命周期', () => {
  // 结算结果 store 一直收着,但 0081 之前没接到界面上——打完一手用户看不到赢了多少。
  it('hand_ended 的 stacks 写进座位筹码:按昵称匹配、非参与者不动、打光就是 0', () => {
    // BUG-20:此前这条消息不带筹码,seats[].points 只有快照和买入会更新——座位上的数字
    // 从入座起一动不动,结算面板却在旁边说「你赢了 4」。现在结算值由服务器随 hand_ended 给。
    applyServerMessage(
      snapshot({
        seats: [
          { seat_position: 3, nickname: 'alice', status: 'playing', points: 500, new_here: false },
          { seat_position: 5, nickname: 'bob', status: 'playing', points: 700, new_here: false },
          // carol 局中入座、没被发牌:她不是参与者,不会出现在 stacks 里
          { seat_position: 7, nickname: 'carol', status: 'sitting_in', points: 800, new_here: true },
        ],
        watchers: [],
      }),
    )
    applyServerMessage({
      type: 'hand_ended',
      winnings: [{ nickname: 'bob', amount: 60 }],
      refunds: [],
      stacks: [
        // alice 打光了。seat_position 故意填错:SeatStack 的注释写明它是信息性的、客户端按
        // **昵称**更新(座位号跨手会易主,0105)——按座位号实现的话这条会丢,测试就红。
        { seat_position: 999, nickname: 'alice', points: 0 },
        { seat_position: 5, nickname: 'bob', points: 670 },
        // 本手离桌者也在 stacks 里(服务端按参与者给),但他已不在 seats——必须安静跳过,不是崩
        { seat_position: 7, nickname: 'ghost', points: 123 },
      ],
    })
    const s = getRoomState()
    expect(s.seats.find((x) => x.nickname === 'alice')?.points).toBe(0)
    expect(s.seats.find((x) => x.nickname === 'bob')?.points).toBe(670)
    // 不在 stacks 里的座位**分毫不动**——「查不到就清零/覆盖」是另一种会把旁观者钱抹掉的实现
    expect(s.seats.find((x) => x.nickname === 'carol')?.points).toBe(800)
    expect(s.seats).toHaveLength(3) // ghost 没有被凭空造出一个座位
    // 打光的人 mySeat().points === 0:这正是买入输入框与 Ready 禁用两道门读的数(BUG-20 的推论后果)
    expect(mySeat(s)?.points).toBe(0)
  })

  it('hand_ended 记下赢取与退还,两者分开', () => {
    applyServerMessage(snapshot())
    applyServerMessage({
      type: 'hand_ended',
      winnings: [{ nickname: 'alice', amount: 120 }],
      refunds: [{ nickname: 'bob', amount: 40 }],
      stacks: [],
    })
    const s = getRoomState()
    expect(s.lastResult?.winnings).toEqual([{ nickname: 'alice', amount: 120 }])
    // 退还是「没人跟的注还给你」,不是赢来的钱,不能并进 winnings
    expect(s.lastResult?.refunds).toEqual([{ nickname: 'bob', amount: 40 }])
  })

  it('新一手开始要清掉上一手的结算,否则面板会挂在新牌局上', () => {
    applyServerMessage(snapshot())
    applyServerMessage({ type: 'hand_ended', winnings: [{ nickname: 'alice', amount: 10 }], refunds: [], stacks: [] })
    expect(getRoomState().lastResult).not.toBeNull()

    applyServerMessage({
      type: 'hand_started', turn_id: 'turn-1',
      hand_seq: 2,
      button_position: 0,
      small_blind: 10,
      big_blind: 20,
      players: [],
      acting_position: null,
      pot: 0,
      last_bet: 20,
      min_raise_to: 40,
    })
    expect(getRoomState().lastResult).toBeNull()
  })

  it('开局底池照服务器给的算:盲注已经在池子里,不是 0', () => {
    applyServerMessage(snapshot())
    applyServerMessage({
      type: 'hand_started', turn_id: 'turn-1',
      hand_seq: 3,
      button_position: 0,
      small_blind: 10,
      big_blind: 20,
      players: [],
      acting_position: null,
      pot: 30,
      last_bet: 20,
      min_raise_to: 40,
    })
    expect(getRoomState().pot).toBe(30)
  })

  it('用户手动关掉后不再显示', () => {
    applyServerMessage(snapshot())
    applyServerMessage({ type: 'hand_ended', winnings: [], refunds: [], stacks: [] })
    clearResult()
    expect(getRoomState().lastResult).toBeNull()
  })
})

describe('连接状态', () => {
  it('setConnection 会推给订阅者,界面据此显示横幅', () => {
    setConnection('reconnecting')
    expect(getRoomState().connection).toBe('reconnecting')
    setConnection('open')
    expect(getRoomState().connection).toBe('open')
  })
})

describe('lastActions(座位旁的动作气泡)', () => {
  it('按动作前的 last_bet 区分 跟注 / 加注,换街清空', () => {
    resetRoom()
    applyServerMessage({
      type: 'hand_started', turn_id: 'turn-1', hand_seq: 1, button_position: 0, small_blind: 1, big_blind: 2,
      players: [
        { seat_position: 0, nickname: 'a', points: 99, bet_amount: 1, status: 'active' },
        { seat_position: 1, nickname: 'b', points: 98, bet_amount: 2, status: 'active' },
      ],
      acting_position: 0, pot: 3, last_bet: 2, min_raise_to: 4,
    })
    applyServerMessage({
      type: 'player_acted', hand_status: 'pre_flop', turn_id: 'turn-2', seat_position: 0, nickname: 'a', action: 'bet', bet_amount: 2, points: 98,
      status: 'active', last_bet: 2, min_raise_to: 4, pot: 4, acting_position: 1,
    })
    expect(getRoomState().lastActions.a).toEqual({ kind: 'call', amount: 2, level: 1 })
    applyServerMessage({
      type: 'player_acted', hand_status: 'pre_flop', turn_id: 'turn-2', seat_position: 1, nickname: 'b', action: 'bet', bet_amount: 8, points: 92,
      status: 'active', last_bet: 8, min_raise_to: 14, pot: 10, acting_position: 0,
    })
    expect(getRoomState().lastActions.b).toEqual({ kind: 'raise', amount: 8, level: 2 })
    applyServerMessage({
      type: 'player_acted', hand_status: 'pre_flop', turn_id: 'turn-2', seat_position: 0, nickname: 'a', action: 'bet', bet_amount: 24, points: 76,
      status: 'active', last_bet: 24, min_raise_to: 40, pot: 32, acting_position: 1,
    })
    expect(getRoomState().lastActions.a).toEqual({ kind: 'raise', amount: 24, level: 3 })
    applyServerMessage({
      type: 'hand_status_changed', status: 'flop', board: [], last_bet: 0, min_raise_to: 2,
      players: getRoomState().players,
    })
    expect(getRoomState().lastActions).toEqual({})
    expect(getRoomState().betLevel).toBe(0)
  })
})
