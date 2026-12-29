// 新记录按登录名隔离。旧版缓存没有账号信息，用户选用并登录成功后才能迁移。
const LEGACY_KEY = 'poker.k_user'
const ACCOUNT_PREFIX = 'poker.k_user.v2:'
const KEY_FORMAT = /^[a-f0-9]{32}$/i
export type KeySource = 'remembered' | 'legacy'

function storedKey(name: string, source: KeySource): string | null {
  if (typeof window === 'undefined') return null
  try {
    const key = window.localStorage.getItem(source === 'legacy' ? LEGACY_KEY : ACCOUNT_PREFIX + name)
    return key && KEY_FORMAT.test(key) ? key.toLowerCase() : null
  } catch {
    // 浏览器禁用存储或条目已损坏，仍能手动输入登录。
    return null
  }
}

export function availableKey(name: string): KeySource | null {
  if (name && storedKey(name, 'remembered')) return 'remembered'
  return storedKey(name, 'legacy') ? 'legacy' : null
}

export type KeyChoice = { key: string } | { use: KeySource }

export function loginKey(name: string, choice: KeyChoice): string | null {
  if ('use' in choice) return storedKey(name, choice.use)
  const key = choice.key.trim()
  return KEY_FORMAT.test(key) ? key.toLowerCase() : null
}

export function forgetDevice(name: string, source: KeySource): boolean {
  try {
    window.localStorage.removeItem(source === 'legacy' ? LEGACY_KEY : ACCOUNT_PREFIX + name)
    return true
  } catch {
    return false
  }
}

/** 仅在登录验证成功后调用。先写入新记录，再清理同一把旧密钥。 */
export function updateDevice(name: string, key: string): string | undefined {
  try {
    window.localStorage.setItem(ACCOUNT_PREFIX + name, key)
    if (storedKey(name, 'legacy') === key) window.localStorage.removeItem(LEGACY_KEY)
  } catch {
    return '浏览器未能更新本机密钥，下次登录请确认使用的是最新密钥。'
  }
}
