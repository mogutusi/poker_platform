import { expect, it } from 'vitest'
import { validNewPassword } from './newPassword'

it('按 Unicode 字符数校验新密码的上下界', () => {
  for (const n of [8, 9, 64, 65]) {
    expect(validNewPassword('V5' + '🌙'.repeat(n - 2))).toBe(n === 9 || n === 64)
  }
})

it('同时要求 ASCII 字母与数字', () => {
  for (const value of ['abcdefghijk', '0123456789', 'Ａ012345678', 'abcdefgh２']) {
    expect(validNewPassword(value)).toBe(false)
  }
  expect(validNewPassword('a5xyz!**-')).toBe(true)
})
