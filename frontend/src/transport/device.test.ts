import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { sm4 } from 'sm-crypto-v2'
import { bytesToHex, hexToBytes } from '../crypto'
import { deviceSnapshot, forgetDevice, loginKey, rememberDevice, SAVE_WARNING } from './device'
import { changeDevicePassword } from './devicePassword'
import { openKey, sealKey } from './deviceVault'
import { changePassword, RestError } from './rest'
import { endSession, startSession } from './session'

vi.mock('./rest', async importOriginal => ({
  ...await importOriginal<typeof import('./rest')>(), changePassword: vi.fn(),
}))

const submit = vi.mocked(changePassword)
const storage = new Map<string, string>()
const slot = 'poker.k_user.v3:alice'
const key = '0123456789abcdeffedcba9876543210'
const oldPassword = '旧密码 test'
const newPassword = '新密码 test'

beforeEach(() => {
  vi.stubGlobal('window', {
    location: { origin: 'http://127.0.0.1:19691' },
    localStorage: {
      getItem: (slot: string) => storage.get(slot) ?? null,
      setItem: (slot: string, value: string) => storage.set(slot, value),
      removeItem: (slot: string) => storage.delete(slot),
    },
  })
  startSession({ sessionId: 'unit', sessionToken: new Uint8Array(32), expiresAt: 1e10, rotateHint: false })
})

afterEach(() => {
  endSession()
  storage.clear()
  submit.mockReset()
  vi.unstubAllGlobals()
})

async function remember() {
  const warning = await rememberDevice('alice', oldPassword, { key }, deviceSnapshot('alice'), () => true)
  expect(warning).toBeUndefined()
  return storage.get(slot)!
}

const unlock = (password: string) => loginKey('alice', password, { use: 'remembered' }, deviceSnapshot('alice'))

it('SM4-GCM 与 RFC 8998 附录 A.1 互通', () => {
  const options = {
    mode: 'gcm', output: 'array', padding: 'none', iv: hexToBytes('00001234567800000000abcd'),
    associatedData: hexToBytes('feedfacedeadbeeffeedfacedeadbeefabaddad2'),
  } as const
  const plain = hexToBytes([...'abcdefea'].map(c => c.repeat(16)).join(''))
  const { output, tag } = sm4.encrypt(plain, hexToBytes(key), options)
  expect(bytesToHex(output)).toBe('17f399f08c67d5ee19d0dc9969c4bb7d5fd46fd3756489069157b282bb200735' +
    'd82710ca5c22f0ccfa7cbf93d496ac15a56834cbcf98c397b4024a2691233b8d')
  expect(bytesToHex(tag)).toBe('83de3541e4c2b58177e065a9bf7b62ec')
  expect(sm4.decrypt(output, hexToBytes(key), { ...options, tag })).toEqual(plain)
})

it('同一密钥每次加密都更新盐和 nonce，拒绝错误口令、其它来源和被修改的记录', async () => {
  const box = await sealKey('alice', oldPassword, key)
  const fresh = await sealKey('alice', oldPassword, key)
  for (const field of ['salt', 'nonce', 'ciphertext', 'tag'] as const) {
    expect(box[field]).not.toEqual(fresh[field])
    await expect(openKey('alice', oldPassword, { ...box, [field]: fresh[field] })).rejects.toThrow()
  }
  await expect(openKey('alice', oldPassword, { ...box, tag: '' })).rejects.toThrow()
  await expect(openKey('alice', newPassword, box)).rejects.toThrow()
  await expect(openKey('bob', oldPassword, box)).rejects.toThrow()
  vi.stubGlobal('window', { location: { origin: 'https://example.org' } })
  await expect(openKey('alice', oldPassword, box)).rejects.toThrow()
}, 15_000)

it('改密被服务器拒绝则恢复原记录，确认成功则只保留新密码对应的密文', async () => {
  const before = await remember()
  submit.mockRejectedValueOnce(new RestError('rejected', 400))
  await expect(changeDevicePassword('alice', oldPassword, newPassword)).rejects.toMatchObject({ status: 400 })
  expect(storage.get(slot)).toBe(before)
  submit.mockResolvedValueOnce({ status: 'ok' })
  expect((await changeDevicePassword('alice', oldPassword, newPassword)).deviceWarning).toBeUndefined()
  expect(JSON.parse(storage.get(slot)!)).not.toHaveProperty('pending')
  await expect(unlock(oldPassword)).rejects.toThrow()
  expect((await unlock(newPassword))?.key).toBe(key)
})

it.each([oldPassword, newPassword])('改密回包丢失后，下一次成功登录仅保留被接受的密文 %#', async accepted => {
  await remember()
  submit.mockRejectedValueOnce(new Error('connection lost'))
  await expect(changeDevicePassword('alice', oldPassword, newPassword)).rejects.toThrow('connection lost')
  const saved = deviceSnapshot('alice')
  const { active, pending } = JSON.parse(saved!.raw!)
  expect(pending).toBeDefined()
  for (const secret of [oldPassword, newPassword, key]) expect(saved!.raw).not.toContain(secret)
  const material = await unlock(accepted)
  expect(material?.key).toBe(key)
  expect(await rememberDevice('alice', accepted, material!, saved, () => true)).toBeUndefined()
  expect(JSON.parse(storage.get(slot)!)).toEqual({ version: 3, active: accepted === newPassword ? pending : active })
})

it('改密期间忘记本机密钥，成功回包不会恢复记录，后续改密也不会重新创建', async () => {
  await remember()
  submit.mockImplementationOnce(async () => {
    forgetDevice('alice', 'remembered')
    return { status: 'ok' }
  })
  await changeDevicePassword('alice', oldPassword, newPassword)
  submit.mockResolvedValueOnce({ status: 'ok' })
  await changeDevicePassword('alice', newPassword, oldPassword)
  expect(storage.size).toBe(0)
})

it('持久化失败不写明文，不阻止服务器改密，提示保管好密钥', async () => {
  const before = await remember()
  window.localStorage.setItem = () => { throw new Error('quota') }
  submit.mockResolvedValueOnce({ status: 'ok' })
  expect((await changeDevicePassword('alice', oldPassword, newPassword)).deviceWarning).toBe(SAVE_WARNING)
  expect(storage.get(slot)).toBe(before)
  expect(submit).toHaveBeenCalledOnce()
})

it('跨标签页忘记旧版记录后，尚未结束的登录不能重新保存它', async () => {
  storage.set('poker.k_user', key)
  const saved = deviceSnapshot('alice')
  const material = await loginKey('alice', oldPassword, { use: 'legacy' }, saved)
  forgetDevice('alice', 'legacy')
  expect(await rememberDevice('alice', oldPassword, material!, saved, () => true)).toBe(SAVE_WARNING)
  expect(storage.size).toBe(0)
})
