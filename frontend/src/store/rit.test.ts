// 0115:发两次 / 7-2 奖励 / 加筹码 / 行动时限 的状态归并。
import { beforeEach, describe, expect, it } from 'vitest'
import { applyServerMessage, getRoomState, resetRoom, setMe } from './room'

beforeEach(() => {
  resetRoom()
  applyServerMessage({
    type: 'state_snapshot', room: 'dev', max_seats: 9, button_position: 0, small_blind: 1, big_blind: 2, buy_in: 200,
    room_status: 'hand_started',
    seats: [
      { seat_position: 0, nickname: 'alice', status: 'playing', points: 0, new_here: false },
      { seat_position: 1, nickname: 'bob', status: 'sitting_in', points: 0, new_here: false },
    ],
    watchers: [], hand_status: 'flop', board: [], pot: 10, last_bet: 0, min_raise_to: 2, acting_position: 0,
    players: [], your_hole_cards: null, free_entry_vote: null, seven_deuce: true, action_timeout: 45,
    rit: null,
  })
})

describe('0115', () => {
  it('snapshot carries the room options and starts the clock', () => {
    const s = getRoomState()
    expect(s.sevenDeuce).toBe(true)
    expect(s.actionTimeout).toBe(45)
    expect(s.turnStartedAt).not.toBeNull()
  })

  it('run it twice: offer → votes → resolved, second board at showdown', () => {
    applyServerMessage({ type: 'rit_offered', players: ['alice', 'bob'], timeout_s: 12 })
    expect(getRoomState().rit?.players).toEqual(['alice', 'bob'])
    expect(getRoomState().turnStartedAt).toBeNull() // 行动钟让位给表态钟
    applyServerMessage({ type: 'rit_voted', nickname: 'alice', agree: true })
    expect(getRoomState().rit?.agreed).toEqual(['alice'])
    applyServerMessage({ type: 'rit_resolved', twice: true })
    expect(getRoomState().rit).toBeNull()
    expect(getRoomState().ritTwice).toBe(true)
    const c = (rank: string, suit: string) => ({ rank, suit }) as never
    applyServerMessage({ type: 'hand_show_down', board: [c('A', 'h')], reveals: [], second_board: [c('K', 'd')] })
    expect(getRoomState().secondBoard).toHaveLength(1)
  })

  it('chips added: seat stack updates now, mid-hand ones wait as pending', () => {
    applyServerMessage({ type: 'chips_added', nickname: 'bob', amount: 200, by: 'yang', applied: 'seat', seat_position: 1, stack: 200 })
    expect(getRoomState().seats.find((s) => s.nickname === 'bob')?.points).toBe(200)
    applyServerMessage({ type: 'chips_added', nickname: 'alice', amount: 100, by: 'yang', applied: 'after_hand' })
    applyServerMessage({ type: 'chips_added', nickname: 'alice', amount: 50, by: 'yang', applied: 'after_hand' })
    expect(getRoomState().pendingTopups.alice).toBe(150)
    applyServerMessage({ type: 'chips_added', nickname: 'alice', amount: 150, by: '', applied: 'seat', seat_position: 0, stack: 150 })
    expect(getRoomState().pendingTopups.alice).toBeUndefined()
    expect(getRoomState().chipNotices).toHaveLength(4)
  })

  it('chip requests: opened, then closed with my result', () => {
    setMe('bob')
    applyServerMessage({ type: 'chip_request_opened', id: 1, nickname: 'bob', amount: 200 })
    applyServerMessage({ type: 'chip_request_opened', id: 2, nickname: 'alice', amount: 50 })
    expect(getRoomState().chipRequests.map((r) => r.nickname)).toEqual(['bob', 'alice'])
    applyServerMessage({ type: 'chip_request_closed', id: 1, nickname: 'bob', amount: 200, outcome: 'approved', by: 'yang' })
    expect(getRoomState().chipRequests.map((r) => r.id)).toEqual([2])
    expect(getRoomState().myRequestResult?.outcome).toBe('approved')
    applyServerMessage({ type: 'chip_request_closed', id: 2, nickname: 'alice', amount: 50, outcome: 'rejected', by: 'yang' })
    expect(getRoomState().myRequestResult?.amount).toBe(200) // 别人的结果不覆盖我的
  })

  it('cards shown keeps the hidden one null and clears on a new hand', () => {
    applyServerMessage({ type: 'cards_shown', nickname: 'alice', seat_position: 0, left: { rank: 'A', suit: 's' } as never, right: null })
    expect(getRoomState().shownCards.alice).toEqual([{ rank: 'A', suit: 's' }, null])
    applyServerMessage({
      type: 'hand_started', button_position: 0, small_blind: 1, big_blind: 2, players: [], acting_position: 0, pot: 3,
      last_bet: 2, min_raise_to: 4,
    } as never)
    expect(getRoomState().shownCards).toEqual({})
  })

  it('rabbit hunt cards are kept until the next hand', () => {
    applyServerMessage({ type: 'rabbit_hunted', nickname: 'bob', board: [], cards: [{ rank: '9', suit: 'h' }] as never })
    expect(getRoomState().rabbit).toEqual({ by: 'bob', cards: [{ rank: '9', suit: 'h' }] })
    applyServerMessage({
      type: 'hand_started', button_position: 0, small_blind: 1, big_blind: 2, players: [], acting_position: 0, pot: 3,
      last_bet: 2, min_raise_to: 4,
    } as never)
    expect(getRoomState().rabbit).toBeNull()
  })

  it('admin flag is kept when another page only updates the nickname', () => {
    setMe('yang', true)
    setMe('yang')
    expect(getRoomState().isAdmin).toBe(true)
  })

  it('seven deuce config and bounty', () => {
    applyServerMessage({ type: 'room_config_changed', small_blind: 1, big_blind: 2, buy_in: 200, seven_deuce: false })
    expect(getRoomState().sevenDeuce).toBe(false)
    applyServerMessage({
      type: 'seven_deuce_bounty', nickname: 'alice', hole_cards: [{ rank: '7', suit: 'c' }, { rank: '2', suit: 'd' }] as never,
      per_player: 4, payers: [{ nickname: 'bob', amount: 4 }], total: 4,
    })
    expect(getRoomState().bounty?.total).toBe(4)
  })
})
