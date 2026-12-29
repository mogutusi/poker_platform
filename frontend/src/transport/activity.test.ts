import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { reportActivity } from './activity'
import { postSealed, RestError } from './rest'
import { endSession, getSession, startSession } from './session'

vi.mock('./rest', async original => ({ ...(await original<typeof import('./rest')>()), postSealed: vi.fn() }))
const send = vi.mocked(postSealed)
const policy = { absolute_exp: 6000, idle_seconds: 300, activity_interval_seconds: 10 }
const login = () => startSession({
  sessionId: 'test', sessionToken: new Uint8Array(32), expiresAt: 1000, rotateHint: false, policy,
})
const expired = vi.fn()
const gesture = () => reportActivity({ isTrusted: true }, 'visible', expired)

beforeEach(() => {
  vi.useFakeTimers()
  login()
})

afterEach(() => {
  endSession()
  send.mockReset()
  expired.mockReset()
  vi.useRealTimers()
})

it('后台、合成输入和时间流逝不续期，有真实输入才按服务端配置节流', async () => {
  send.mockResolvedValue({ ...policy, exp: 1250 })
  await reportActivity({ isTrusted: true }, 'hidden', expired)
  await reportActivity({ isTrusted: false }, 'visible', expired)
  expect(send).not.toHaveBeenCalled()
  await gesture()
  await vi.advanceTimersByTimeAsync(9999)
  await gesture()
  expect(send).toHaveBeenCalledOnce()
  expect(send).toHaveBeenCalledWith('/user/renew', {})
  expect(getSession()?.expiresAt).toBe(1250)
  await vi.advanceTimersByTimeAsync(60000)
  expect(send).toHaveBeenCalledOnce()
  await gesture()
  expect(send).toHaveBeenCalledTimes(2)
})

it('响应不能改写绝对期限、回退已续的空闲期限或更改服务器配置', async () => {
  send.mockResolvedValueOnce({ ...policy, exp: 7000 })
    .mockResolvedValueOnce({ ...policy, exp: 900 })
    .mockResolvedValueOnce({ ...policy, exp: 3000, absolute_exp: 9000 })
  for (let i = 0; i < 3; i++) {
    await gesture()
    await vi.advanceTimersByTimeAsync(10000)
    expect(getSession()?.expiresAt).toBe(1000)
  }
})

it('网络失败等待下次活动，401 才要求重新登录', async () => {
  send.mockRejectedValueOnce(new Error('network')).mockRejectedValueOnce(new RestError('expired', 401))
  await gesture()
  expect(getSession()).toBeTruthy()
  await vi.advanceTimersByTimeAsync(10000)
  await gesture()
  expect(getSession()).toBeNull()
  expect(expired).toHaveBeenCalledOnce()
})

it('旧会话的续期响应不能注销新账号', async () => {
  const pending = Promise.withResolvers<never>()
  send.mockReturnValueOnce(pending.promise)
  const stale = gesture()
  const next = login()
  pending.reject(new RestError('expired', 401))
  await stale
  expect(getSession()).toBe(next)
  expect(expired).not.toHaveBeenCalled()
})
