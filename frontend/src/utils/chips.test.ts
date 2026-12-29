import { it, expect } from 'vitest'
import { chipAmount, grantCapacity, validReference } from './chips'

it('发放同时计入账户和已确认桌额，包含本手锁住的筹码', () => {
  const holder = { points: 80000 }
  expect(grantCapacity(holder, 100000)).toBe(20000)
  expect(grantCapacity({ ...holder, table_points: 12000 }, 100000)).toBe(8000)
  expect(grantCapacity({ ...holder, grant_capacity: 8000 }, 100000)).toBe(8000)
  expect(grantCapacity({ ...holder, grant_capacity: 0 }, 100000)).toBe(0)
  expect(grantCapacity({ ...holder, table_points: 24000 }, 100000)).toBe(0)
  expect(grantCapacity(holder, 50000)).toBe(0)
  expect(grantCapacity(holder, 2000000)).toBe(1000000)
})

it('金额只接受额度内的正整数，提现可超过加码单笔上限', () => {
  for (const text of ['-1', '', '0', '1.9', '1e2', '1 ', '99.0', '101']) expect(chipAmount(text, 100)).toBeNull()
  expect(chipAmount('100', 100)).toBe(100)
  expect(chipAmount('1000001', 1000001)).toBe(1000001)
})

it('凭证和理由不能为空或超过一百个字符', () => {
  expect(validReference('  ')).toBe(false)
  expect(validReference('  ' + '🚀'.repeat(100))).toBe(true)
  expect(validReference('测'.repeat(101))).toBe(false)
})
