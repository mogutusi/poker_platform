// 会话与秘密的存放处。分级见 docs/transport.md §六:
//   K_user        → 登录成功后浏览器按账号加密保存（device.ts）
//   session_token → 只在内存(能派生所有帧密钥,泄露等于会话被接管;刷新页面即重登)
//   seq           → 按会话计,跨 ws 重连继续累加;只有重新登录才归零

import { type ChannelKeys, deriveRestKeys, deriveWsKeys } from '@/crypto'

export interface SessionPolicy {
  absolute_exp: number
  idle_seconds: number
  activity_interval_seconds: number
}

/** 一次登录换回的会话。token 是秘密,只活在内存里。 */
export interface Session {
  sessionId: string
  sessionToken: Uint8Array
  /** 服务端最后告知的空闲到期时间。WS 操作也会续期，不能据此提前拒绝响应。 */
  expiresAt: number
  policy?: SessionPolicy
  /** true 表示服务器是用旧钥认出你的,应尽快找管理员换新 K_user。 */
  rotateHint: boolean
  /** 登录已成功，但浏览器未能更新本地存储。 */
  deviceWarning?: string
  ws: ChannelKeys
  rest: ChannelKeys
  /** 退出或切换账户时终止在途媒体传输及当前会话的本地工作线程。 */
  mediaSignal: AbortSignal
}

// 只在登录身份变化时通知界面。续期和 WS 重连保留同一会话。
const listeners = new Set<() => void>()

export function subscribeSession(listener: () => void): () => void {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}

let current: Session | null = null
let media: AbortController | undefined

/**
 * ws 发送序号。按会话计、不按连接计:重连后必须接着往上加,
 * 从 0 重来会被服务器判 stale_seq 拒掉,然后陷入重连死循环。
 */
let wsSendSeq = 0n
/** 已见过的服务器帧最大 seq,用于严格单调校验。 */
let wsSeenSeq = 0n
/** REST 请求序号,与 ws 各自独立(密钥已分域,seq 空间天然分开)。 */
let restSeq = 0n

export function startSession(params: {
  sessionId: string
  sessionToken: Uint8Array
  expiresAt: number
  policy?: SessionPolicy
  rotateHint: boolean
}): Session {
  media?.abort()
  media = new AbortController()
  current = {
    sessionId: params.sessionId,
    sessionToken: params.sessionToken,
    expiresAt: params.expiresAt,
    policy: params.policy,
    rotateHint: params.rotateHint,
    ws: deriveWsKeys(params.sessionToken),
    rest: deriveRestKeys(params.sessionToken),
    mediaSignal: media.signal,
  }
  wsSendSeq = 0n
  wsSeenSeq = 0n
  restSeq = 0n
  for (const listener of listeners) listener()
  return current
}

export function getSession(): Session | null {
  return current
}

export function requireSession(): Session {
  if (!current) throw new Error('not logged in')
  return current
}

export function endSession(): void {
  media?.abort()
  media = undefined
  current = null
  wsSendSeq = 0n
  wsSeenSeq = 0n
  restSeq = 0n
  for (const listener of listeners) listener()
}

/** 取下一个 ws 发送序号。首帧是 1。 */
export function nextWsSeq(): bigint {
  wsSendSeq += 1n
  return wsSendSeq
}

/** 校验服务器帧的 seq 严格递增;不新鲜就拒(重放或乱序)。 */
export function acceptServerSeq(seq: bigint): boolean {
  if (seq <= wsSeenSeq) return false
  wsSeenSeq = seq
  return true
}

/** 取下一个 REST 序号。重试必须重封新 seq,原样重发会被判重放。 */
export function nextRestSeq(): bigint {
  restSeq += 1n
  return restSeq
}
