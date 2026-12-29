import { postSealed, RestError } from './rest'
import { endSession, getSession, type Session, type SessionPolicy } from './session'

const nextAllowed = new WeakMap<Session, number>()

/** 仅在可见页面发生真实手势时发请求。按登录下发的间隔节流，不给闲置标签页安排续期定时器。 */
export async function reportActivity(
  event: Pick<Event, 'isTrusted'>,
  visibility: DocumentVisibilityState,
  expired: () => void,
) {
  if (!event.isTrusted || visibility !== 'visible') return
  const session = getSession()
  const policy = session?.policy
  if (!session || !policy) return
  const now = performance.now()
  if (now < (nextAllowed.get(session) ?? 0)) return
  nextAllowed.set(session, now + policy.activity_interval_seconds * 1000)
  try {
    const status = await postSealed<SessionPolicy & { exp: number }>('/user/renew', {})
    if (session !== getSession() || status.absolute_exp !== policy.absolute_exp ||
        status.idle_seconds !== policy.idle_seconds ||
        status.activity_interval_seconds !== policy.activity_interval_seconds ||
        !Number.isFinite(status.exp) || status.exp > policy.absolute_exp) return
    session.expiresAt = Math.max(session.expiresAt, status.exp)
  } catch (error) {
    // 网络暂时不可用时等待下次用户活动。旧请求不可清除新登录的会话。
    if (error instanceof RestError && error.status === 401 && getSession() === session) {
      endSession()
      expired()
    }
  }
}
