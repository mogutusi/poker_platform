// 登录握手(见 docs/transport.md §一 / service/docs/auth.md §登录握手)。
// 用 K_user 加密一来一回,换回会话凭证;token 只在这一次被 K_user 护着下发,之后绝不上线。

import { hexToBytes } from '@/crypto'
import { loginRequest } from './envelopes'
import { API_BASE_URL } from './config'
import { deviceSnapshot, loginKey, rememberDevice, type KeyChoice } from './device'
import { VaultUnavailable } from './deviceVault'
import { desktop, desktopRuntime } from './desktop'
import { getSession, startSession, type Session, type SessionPolicy } from './session'

let latestAttempt: symbol | undefined

export class LoginError extends Error {
  constructor(
    message: string,
    readonly kind: 'no_key' | 'unlock' | 'rejected' | 'bad_response' | 'network' | 'throttled' | 'update' | 'restart',
    readonly retryAfter?: number,
  ) {
    super(message)
  }
}

type DesktopReply =
  | { kind: LoginError['kind']; message?: string; retryAfter?: number }
  | { kind: 'ok'; sessionId: string; gameKey: string; expiresAt: number; policy: SessionPolicy; rotateHint?: boolean; deviceWarning?: string }

async function desktopLogin(password: string, stillCurrent: () => boolean, onUpdating?: () => void) {
  let reply: DesktopReply
  let unsubscribe: (() => void) | undefined
  try {
    const { Call, Events } = await desktopRuntime()
    // Only a verified newer release emits this event. Normal logins stay on the form.
    if (onUpdating) {
      unsubscribe = Events.On('poker:updating', () => {
        if (stillCurrent()) onUpdating()
      })
    }
    reply = await Call.ByName<DesktopReply>('main.Client.Login', password)
  } catch {
    throw new LoginError('无法连接登录程序，请重新启动。', 'network')
  } finally {
    unsubscribe?.()
  }
  if (!stillCurrent() || !reply?.kind) throw new LoginError('登录请求已失效', 'bad_response')
  if (reply.kind !== 'ok') {
    const retry = reply.kind === 'throttled' ? Math.min(30, Math.max(1, reply.retryAfter || 5)) : undefined
    throw new LoginError(reply.message || '登录失败，请稍后重试。', reply.kind, retry)
  }
  if (!/^[A-Za-z0-9_-]{22}$/.test(reply.sessionId) || !/^[0-9a-f]{64}$/i.test(reply.gameKey) ||
      !Number.isFinite(reply.expiresAt) || !Number.isFinite(reply.policy?.absolute_exp) ||
      !Number.isFinite(reply.policy.idle_seconds) || !Number.isFinite(reply.policy.activity_interval_seconds)) {
    throw new LoginError('登录程序返回了无效的游戏会话。', 'bad_response')
  }
  const session = startSession({
    sessionId: reply.sessionId, sessionToken: hexToBytes(reply.gameKey), expiresAt: reply.expiresAt,
    policy: reply.policy, rotateHint: !!reply.rotateHint,
  })
  session.deviceWarning = reply.deviceWarning
  return session
}

/** 桌面版只把密码交给本地 Go。网页版沿用客户端加密登录。 */
export async function login(name: string, password: string, choice?: KeyChoice, onUpdating?: () => void): Promise<Session> {
  const previous = getSession()
  if (desktop && previous) throw new LoginError('请先退出当前会话，再重新登录。', 'rejected')
  const attempt = Symbol()
  latestAttempt = attempt
  const stillCurrent = () => attempt === latestAttempt && getSession() === previous
  if (desktop) return desktopLogin(password, stillCurrent, onUpdating)
  if (!choice) throw new LoginError('请输入 K_user 密钥。', 'no_key')
  const saved = deviceSnapshot(name)
  let unlocked
  try { unlocked = await loginKey(name, password, choice, saved) }
  catch (err) {
    if (err instanceof VaultUnavailable) {
      throw new LoginError('本机解锁组件加载失败，请重试或手动输入 K_user。', 'network')
    }
    throw new LoginError('无法解锁本机密钥，请检查密码或重新输入 K_user。', 'unlock')
  }
  if (!unlocked) throw new LoginError('请输入管理员发给你的 32 位十六进制 K_user 密钥。', 'no_key')
  if (!stillCurrent()) throw new LoginError('登录请求已失效', 'bad_response')
  const request = loginRequest(name, password, hexToBytes(unlocked.key))

  let res: Response
  try {
    res = await fetch(`${API_BASE_URL}/user/login`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(request.body),
    })
  } catch {
    throw new LoginError('连不上服务器', 'network')
  }

  if (res.status === 429) {
    const value = res.headers.get('Retry-After')?.trim() ?? ''
    const seconds = /^\d+$/.test(value) ? Math.min(30, Math.max(1, Number(value))) : 5
    throw new LoginError('登录请求较多，请稍后再试。', 'throttled', seconds)
  }
  if (res.status === 401) throw new LoginError('账号、密码或密钥不对', 'rejected')
  if (!res.ok) throw new LoginError('登录服务暂不可用，请稍后重试。', 'network')

  let decoded
  try {
    decoded = request.open(await res.json())
  } catch {
    throw new LoginError('登录响应校验失败，请检查设备时间和登录密钥。', 'bad_response')
  }
  if (!stillCurrent()) throw new LoginError('登录请求已失效', 'bad_response')
  const deviceWarning = await rememberDevice(name, password, unlocked, saved, stillCurrent)
  if (!stillCurrent()) throw new LoginError('登录请求已失效', 'bad_response')

  const session = startSession({
    sessionId: decoded.session_id,
    sessionToken: hexToBytes(decoded.session_token),
    expiresAt: decoded.exp,
    policy: decoded.policy,
    rotateHint: decoded.rotate === true,
  })
  session.deviceWarning = deviceWarning
  return session
}
