import { describe, expect, it } from 'vitest'
import { zhHandName } from './handName'

describe('zhHandName', () => {
  it.each([
    ['Ace high', 'A高'],
    ['Pair of Nines', '一对9'],
    ['Ten high straight', '十高顺子'],
    ['Two pair, Kings and Nines', '两对 K和9'],
    ['Three of a kind, Aces', '三条A'],
    ['Aces full of Kings', '葫芦 A带K'],
    ['Queen high flush', 'Q高同花'],
    ['Four of a kind, Sixes', '四条6'],
    ['Five high straight flush', '5高同花顺'],
    ['Royal flush', '皇家同花顺'],
    ['Pair of Deuces', '一对2'],
    ['something else', 'something else'],
  ])('%s → %s', (en, zh) => expect(zhHandName(en)).toBe(zh))
})
