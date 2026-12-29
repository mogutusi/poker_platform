import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { postSealed, RestError } from './rest'
import { endSession, startSession } from './session'
import { confirmWithdrawal, fetchWallet, grantChips, requestWithdrawal, resolveWithdrawal } from './wallet'

vi.mock('./rest', async (original) => ({ ...(await original<typeof import('./rest')>()), postSealed: vi.fn() }))
const send = vi.mocked(postSealed)
const login = () => startSession({ sessionId: 'test', sessionToken: new Uint8Array(32), expiresAt: 0, rotateHint: false })
const id = (index: number) => (send.mock.calls[index][1] as { client_id: string }).client_id
beforeEach(() => { login() })
afterEach(() => {
  send.mockReset()
  endSession()
})

it('同笔直发只提交一次，网络重试复用业务 ID，明确成功后新建 ID', async () => {
  send.mockRejectedValueOnce(new Error('connection lost')).mockResolvedValue({ id: 3, status: 'issuing' })
  const request = () => grantChips(7, 81, '  补发  ')
  const first = request()
  expect(request()).toBe(first)
  await expect(first).rejects.toThrow()
  await request()
  await request()
  expect(send).toHaveBeenCalledTimes(3)
  expect(send).toHaveBeenCalledWith('/admin/grant', { uid: 7, amount: 81, reason: '补发', client_id: id(0) })
  expect(id(0)).toMatch(/^[a-zA-Z0-9-]{16,64}$/)
  expect(id(1)).toBe(id(0))
  expect(id(2)).not.toBe(id(0))
})

it('提现重试区分网络故障和明确拒绝，也不跨会话复用', async () => {
  send.mockRejectedValueOnce(new Error('lost')).mockRejectedValueOnce(new RestError('conflict', 409))
    .mockRejectedValueOnce(new Error('lost')).mockResolvedValue({ id: 1, status: 'pending' })
  for (let i = 0; i < 3; i++) await expect(requestWithdrawal(33)).rejects.toThrow()
  login()
  await requestWithdrawal(33)
  expect(id(0)).toBe(id(1))
  expect(id(2)).not.toBe(id(1))
  expect(id(3)).not.toBe(id(2))
})

it('仅按游标读本人流水，提现处理和本人确认按申请编号区分', async () => {
  send.mockResolvedValue({})
  await fetchWallet(8)
  await resolveWithdrawal(21, false, '  金额有误 ')
  await resolveWithdrawal(22, true, ' payment-1 ')
  await confirmWithdrawal(22)
  expect(send.mock.calls).toEqual([
    ['/chips/wallet', { before: 8 }],
    ['/admin/withdrawal', { id: 21, paid: false, reference: '金额有误' }],
    ['/admin/withdrawal', { id: 22, paid: true, reference: 'payment-1' }],
    ['/chips/confirm', { id: 22 }],
  ])
})
