import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it, vi } from 'vitest'
import { getRoomState, type RoomState } from '@/store/room'
import { useRoom } from '@/store/useRoom'
import HandResult from './HandResult'

vi.mock('@/store/useRoom', () => ({ useRoom: vi.fn() }))

function panel(overrides: Partial<RoomState>) {
  vi.mocked(useRoom).mockReturnValue({ ...getRoomState(), me: 'A', ...overrides })
  return renderToStaticMarkup(createElement(HandResult, { onDismiss: vi.fn() })).replace(/<[^>]*>/g, '')
}

it('发两次各赢一次时展示合计分配，不把分得的筹码标成净盈利', () => {
  const text = panel({
    secondBoard: [{ rank: 'A', suit: 's' }],
    lastResult: { winnings: [{ nickname: 'A', amount: 100 }, { nickname: 'B', amount: 100 }], refunds: [] },
  })
  expect(text).toContain('两次合计')
  expect(text).toContain('你分得底池 100')
  expect(text).toContain('分配金额含本人投入，净盈亏见手牌记录')
  expect(text).not.toMatch(/你赢了|\+100|退还|7-2/)
})

it('主池和边池的分配与未跟注退还分列，注明 7-2 奖惩另计', () => {
  const text = panel({
    sevenDeuce: true,
    lastResult: {
      winnings: [{ nickname: 'B', amount: 60 }, { nickname: 'A', amount: 1234 }],
      refunds: [{ nickname: 'A', amount: 400 }],
    },
  })
  expect(text).toContain('你分得底池 1,234')
  expect(text).toContain('7-2 奖励与扣款另计')
  expect(text).toContain('退还无人跟注的筹码A(你)400')
  expect(text).not.toMatch(/两次合计|1,634|\+400/)
})

it('未分得底池的玩家、观战者和没有结算的状态分别展示', () => {
  const lastResult = { winnings: [{ nickname: 'B', amount: 100 }], refunds: [] }
  expect(panel({
    lastResult,
    players: [{ nickname: 'A', seat_position: 0, points: 0, bet_amount: 0, status: 'allin' }],
  })).toContain('你未分得底池')
  expect(panel({ lastResult })).toContain('底池分配')
  expect(panel({ lastResult: null })).toBe('')
})
