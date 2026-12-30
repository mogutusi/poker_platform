import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import PokerCard from './PokerCard'
import type { Card } from '@/types/poker'

describe('对手小牌', () => {
  const small = (rank: Card['rank'], suit: Card['suit'], isHidden = false) =>
    renderToStaticMarkup(createElement(PokerCard, { card: { rank, suit, value: 0 }, isHidden, size: 'sm' }))

  it('两位数点数与花色同时可读，红桃人头牌不叠加大图的补丁', () => {
    const ten = small('10', 'spades')
    expect(ten).toContain('aria-label="10 of spades"')
    expect(ten).toContain('>10</text>')
    expect(ten).toContain('lucide-spade')
    expect(ten).not.toContain('/cards/10s.png')
    const king = small('K', 'hearts')
    expect(king).toContain('lucide-heart')
    expect(king).not.toContain('<g transform=')
  })

  it('扣牌不输出点数、花色或亮牌标记', () => {
    const back = small('K', 'hearts', true)
    expect(back).toBe(small('10', 'spades', true))
    expect(back).toContain('/cards/back.png')
    expect(back).not.toContain('data-card-face')
  })
})

function render(rank: Card['rank'], suit: Card['suit'], isHidden = false, size: 'md' | 'lg' = 'md') {
  return renderToStaticMarkup(createElement(PokerCard, { card: { rank, suit, value: 0 }, isHidden, size }))
}

describe('牌图加载前的即时牌面', () => {
  it.each(['md', 'lg'] as const)('%s 图片还没到就能看清点数与花色，扣牌不生成兜底牌面', (size) => {
    const face = render('8', 'spades', false, size)
    expect(face).toContain('data-card-placeholder')
    expect(face).toContain('>8</text>')
    expect(face).toContain('lucide-spade')
    expect(face).toContain('/cards/8s.png')
    expect(render('2', 'diamonds', false, size)).toContain('lucide-diamond')
    expect(render('8', 'spades', true, size)).not.toContain('data-card-placeholder')
  })
})

describe('黑桃 10 的角标', () => {
  it('普通公共牌完整显示四角，修补花色和牌图使用同样的缩放方式', () => {
    for (const card of [
      { rank: '10', suit: 'spades' }, { rank: 'K', suit: 'hearts' },
    ] as const) {
      const markup = renderToStaticMarkup(createElement(PokerCard, {
        card: { ...card, value: 0 }, fit: 'contain',
      }))
      expect(markup).toContain('object-contain')
      expect(markup).toContain('preserveAspectRatio="xMidYMid meet"')
    }
  })

  it.each(['md', 'lg'] as const)('%s 正面只补一个旋转后的黑桃，扣牌不透露牌面', (size) => {
    const ten = render('10', 'spades', false, size)
    expect(ten).toContain('rotate(180 149.5 230)')
    expect(ten.match(/<image href="\/cards\/10s\.png"/g)).toHaveLength(1)
    expect(ten.match(/data-card-face/g)).toHaveLength(1)
    expect(render('10', 'spades', true, size)).toBe(render('2', 'clubs', true, size))
  })

  it('其他花色的 10 和其他黑桃保留原有角标', () => {
    for (const [suit, code] of [['hearts', 'h'], ['diamonds', 'd'], ['clubs', 'c']] as const) {
      const ten = render('10', suit)
      expect(ten).toContain(`/cards/10${code}.png`)
      expect(ten).not.toContain('<image')
      expect(ten).not.toContain('<g transform=')
    }
    expect(render('9', 'spades')).not.toContain('<image')
  })
})

describe('红桃人头牌', () => {
  for (const rank of ['J', 'Q', 'K'] as const) {
    it(`${rank} 的两个红桃标记只在正面出现`, () => {
      const face = render(rank, 'hearts')
      expect(face).toContain(`/cards/${rank}h.png`)
      expect(face.match(/<g transform=/g)).toHaveLength(2)
      expect(render(rank, 'diamonds')).not.toContain('<g transform=')
      expect(render(rank, 'hearts', true)).toBe(render('2', 'clubs', true))
    })
  }
})
