import type { EncryptedKey } from '../crypto/deviceVault'
import { openKey, sealKey, VaultUnavailable } from './deviceVault'

const LEGACY = 'poker.k_user'
const V2 = 'poker.k_user.v2:'
const V3 = 'poker.k_user.v3:'
const KEY_FORMAT = /^[a-f0-9]{32}$/i
export type KeySource = 'remembered' | 'legacy'
export type KeyChoice = { key: string } | { use: KeySource; unlockPassword?: string }
export type DeviceSnapshot = { raw: string | null; v2: string | null; legacy: string | null }
type RecordV3 = { version: 3; active: EncryptedKey; pending?: EncryptedKey }
type Unlocked = { key: string; reusable?: EncryptedKey; fromLegacy?: boolean }

export function deviceSnapshot(name: string): DeviceSnapshot | undefined {
  try {
    const store = window.localStorage
    return { raw: store.getItem(V3 + name), v2: store.getItem(V2 + name), legacy: store.getItem(LEGACY) }
  } catch { return undefined }
}

function validKey(key?: string | null): key is string {
  return typeof key === 'string' && KEY_FORMAT.test(key)
}

export function availableKey(name: string): KeySource | null {
  if (!name) return null
  const saved = deviceSnapshot(name)
  if (saved?.raw != null || validKey(saved?.v2)) return 'remembered'
  return validKey(saved?.legacy) ? 'legacy' : null
}

function parseRecord(raw: string): RecordV3 {
  if (raw.length > 2048) throw new Error('invalid record')
  const record = JSON.parse(raw)
  if (record?.version !== 3 || !record.active) throw new Error('unknown record')
  return record
}

// 仅显式选择“用旧密码解锁”时用旧密码解密。发给服务器的登录请求始终用当前密码。
export async function loginKey(
  name: string, password: string, choice: KeyChoice, saved: DeviceSnapshot | undefined,
): Promise<Unlocked | null> {
  if ('key' in choice) {
    const key = choice.key.trim().toLowerCase()
    return validKey(key) ? { key } : null
  }
  if (choice.use === 'remembered' && saved?.raw != null) {
    const { active, pending } = parseRecord(saved.raw)
    const unlock = choice.unlockPassword ?? password
    let box = active
    let key: string
    try { key = await openKey(name, unlock, active) }
    catch (err) {
      if (!pending || err instanceof VaultUnavailable) throw err
      box = pending
      key = await openKey(name, unlock, pending)
    }
    return { key, reusable: unlock === password ? box : undefined }
  }
  const key = choice.use === 'legacy' ? saved?.legacy : saved?.v2
  return validKey(key) ? { key: key.toLowerCase(), fromLegacy: choice.use === 'legacy' } : null
}

export function forgetDevice(name: string, source: KeySource): boolean {
  try {
    const store = window.localStorage
    if (source === 'legacy') store.removeItem(LEGACY)
    else {
      store.removeItem(V2 + name)
      store.removeItem(V3 + name)
    }
    return true
  } catch { return false }
}

function replaceRecord(name: string, before: DeviceSnapshot, next: RecordV3, fromLegacy = false): DeviceSnapshot {
  const current = deviceSnapshot(name)
  if (!current || current.raw !== before.raw || current.v2 !== before.v2 ||
      (fromLegacy && current.legacy !== before.legacy)) throw new Error('device changed')
  const raw = JSON.stringify(next)
  if (raw !== current.raw) window.localStorage.setItem(V3 + name, raw)
  return { ...current, raw }
}

export const SAVE_WARNING = '未能更新本机密钥。请保管好 K_user，必要时重新输入。要清除旧记录，可在登录页输入账号后选择“忘记此设备”。'

/** 只在登录响应验证通过后执行。先写密文，成功后再清除旧缓存。 */
export async function rememberDevice(
  name: string, password: string, unlocked: Unlocked, saved: DeviceSnapshot | undefined,
  stillCurrent: () => boolean,
): Promise<string | undefined> {
  if (!saved) return SAVE_WARNING
  try {
    const active = unlocked.reusable ?? await sealKey(name, password, unlocked.key)
    if (!stillCurrent()) return SAVE_WARNING
    const current = replaceRecord(name, saved, { version: 3, active }, unlocked.fromLegacy)
    if (current.v2 != null) window.localStorage.removeItem(V2 + name)
    if (current.legacy?.toLowerCase() === unlocked.key) window.localStorage.removeItem(LEGACY)
  } catch { return SAVE_WARNING }
}

// 以单条记录暂存两份密文，避免改密提交后页面关闭或回包丢失导致无法登录。
// 没有本机记录时不重新保存。旧版明文只在下一次登录成功后迁移。
export async function stagePasswordChange(name: string, oldPassword: string, newPassword: string) {
  const saved = deviceSnapshot(name)
  if (!saved || saved.v2 != null) throw new Error('device storage unavailable or legacy')
  if (saved.raw == null) return undefined
  const prior = parseRecord(saved.raw)
  const unlocked = await loginKey(name, oldPassword, { use: 'remembered' }, saved)
  if (!unlocked?.reusable) throw new Error('cannot unlock device')
  const active = unlocked.reusable
  const pending = await sealKey(name, newPassword, unlocked.key)
  const staged = replaceRecord(name, saved, { version: 3, active, pending })
  return (accepted: boolean) => {
    replaceRecord(name, staged, accepted ? { version: 3, active: pending } : prior)
  }
}
