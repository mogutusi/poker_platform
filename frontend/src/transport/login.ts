// 登录握手(见 docs/transport.md §一 / service/docs/auth.md §登录握手)。
// 用 K_user 加密一来一回,换回会话凭证;token 只在这一次被 K_user 护着下发,之后绝不上线。

import { hexToBytes } from '@/crypto'
import { loginRequest } from './envelopes'
import { API_BASE_URL } from './config'
import { loginKey, updateDevice, type KeyChoice } from './device'
import { getSession, startSession, type Session } from './session'

let latestAttempt: symbol | undefined

export class LoginError extends Error {
  constructor(
    message: string,
    readonly kind: 'no_key' | 'rejected' | 'bad_response' | 'network' | 'throttled',
    readonly retryAfter?: number,
  ) {
    super(message)
  }
}

/** 登录验证通过前，输入的密钥只存在于本次请求的内存中。 */
export async function login(name: string, password: string, choice: KeyChoice): Promise<Session> {
  const key = loginKey(name, choice)
  if (!key) throw new LoginError('请输入管理员发给你的 32 位十六进制 K_user 密钥。', 'no_key')

  const previous = getSession()
  const attempt = Symbol()
  latestAttempt = attempt
  const request = loginRequest(name, password, hexToBytes(key))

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
  if (attempt !== latestAttempt || getSession() !== previous) throw new LoginError('登录请求已失效', 'bad_response')

  const session = startSession({
    sessionId: decoded.session_id,
    sessionToken: hexToBytes(decoded.session_token),
    expiresAt: decoded.exp,
    policy: decoded.policy,
    rotateHint: decoded.rotate === true,
  })
  if ('key' in choice || choice.use === 'legacy') session.deviceWarning = updateDevice(name, key)
  return session
}
