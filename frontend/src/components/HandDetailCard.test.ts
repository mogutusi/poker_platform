import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import type { HandRecord } from '@/transport/rest'
import { HandDetailCard, HistoryBoards } from './HandDetailCard'

const board = ['Ah', 'Kd', 'Qc', '2s', '7h']
const second = ['Ah', 'Kd', 'Qc', 'Qh', '3d']
const hand: HandRecord = {
  id: 1, dedupe_key: 'demo:1', start_time: '2026-02-01T10:00:00Z', end_time: '2026-02-01T10:01:00Z',
  board, second_board: second, final_pot: 200, big_blind: 20, button_position: 0,
  participants: [
    { nickname: 'Me', seat_position: 0, initial_points: 100, final_points: 100, net: 0, showed: true, hole_cards: ['Ac', 'Ad'] },
    { nickname: 'Other', seat_position: 1, initial_points: 100, final_points: 100, net: 0, showed: false, hole_cards: null },
  ],
}

function codes(markup: string) {
  return Array.from(markup.matchAll(/data-card="([^"]+)"/g), m => m[1])
}

describe('手牌历史的发两次记录', () => {
  it.each([true, false])('按顺序显示两组完整公共牌，保留共用翻牌，compact=%s', compact => {
    const html = renderToStaticMarkup(createElement(HistoryBoards, { hand, compact }))
    expect(codes(html)).toEqual([...board, ...second])
    expect(html).toContain('第一组公共牌')
    expect(html).toContain('第二组公共牌')
  })

  it('详情只列一次整手净盈亏，不泄露未公开的底牌', () => {
    const html = renderToStaticMarkup(createElement(HandDetailCard, { hand, me: 'Me' }))
    expect(html).toContain('发两次')
    expect(html.match(/我的整手净盈亏/g)).toHaveLength(1)
    expect(codes(html)).toEqual([...board, ...second, 'Ac', 'Ad'])
    expect(html.match(/底牌未公开/g)).toHaveLength(2)
  })

  it('单次与旧接口只画一组，未发的街仍保留空槽', () => {
    for (const second_board of [undefined, []]) {
      const one = { ...hand, board: board.slice(0, 3), second_board }
      const html = renderToStaticMarkup(createElement(HandDetailCard, { hand: one, me: 'Me' }))
      expect(html).not.toContain('发两次')
      expect(html.match(/data-testid="hand-board"/g)).toHaveLength(1)
      expect(html.match(/border-dashed/g)).toHaveLength(2)
      expect(html).toContain('我的盈亏')
    }
  })

  it('翻牌前结束的摘要仍显示提示', () => {
    const html = renderToStaticMarkup(createElement(HistoryBoards, { hand: { board: [] }, compact: true }))
    expect(html).toContain('翻牌前结束')
    expect(codes(html)).toEqual([])
  })
})
