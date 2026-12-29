import { fetchImage, fetchLibrary, type MediaLibrary } from '@/transport/media'
import { getSession, type Session } from '@/transport/session'

const stores = new WeakMap<Session, MediaStore>()

/** 只保存当前会话的清单及最近使用的小图。退出后，旧队列不得借用新账号的请求凭据。 */
class MediaStore {
  private state: { library?: MediaLibrary; failed?: boolean } = {}
  private listeners = new Set<() => void>()
  private timer?: ReturnType<typeof setTimeout>
  private latest?: Promise<void>
  private readonly images = new Map<string, string>()
  private readonly pending = new Map<string, Promise<string>>()
  private readonly waiters: (() => void)[] = []
  private active = 0

  constructor(private readonly session: Session) {}

  private schedule() {
    clearTimeout(this.timer)
    if (!this.listeners.size || this.session !== getSession() || !this.state.library) return
    this.timer = setTimeout(() => {
      if (document.hidden) this.schedule()
      else void this.refresh()
    }, this.state.library.limits.refresh_seconds * 1000)
  }

  snapshot = () => this.state
  subscribe = (listener: () => void) => {
    this.listeners.add(listener)
    if (this.listeners.size === 1) void this.refresh()
    return () => {
      this.listeners.delete(listener)
      if (!this.listeners.size) clearTimeout(this.timer)
    }
  }

  // 写入后必须读取新清单，延迟到达的旧清单不可覆盖新状态。
  refresh = (force = false): Promise<void> => {
    if (this.session !== getSession()) return Promise.resolve()
    if (!force && this.latest) return this.latest
    const request = fetchLibrary().then(
      library => {
        if (this.latest !== request || this.session !== getSession()) return
        this.state = { library }
        const keep = new Set([...library.avatars, ...library.emotes].map(item => item.id))
        for (const id of this.images.keys()) if (!keep.has(id)) this.images.delete(id)
        while (this.images.size > library.limits.cache_entries) this.images.delete(this.images.keys().next().value!)
      },
      () => {
        if (this.latest === request) this.state = { ...this.state, failed: true }
      },
    ).finally(() => {
      if (this.latest !== request) return
      this.latest = undefined
      this.schedule()
      this.listeners.forEach(notify => notify())
    })
    this.latest = request
    return request
  }

  image(id: string): Promise<string> {
    if (this.session !== getSession()) return Promise.reject(new Error('session changed'))
    const cached = this.images.get(id)
    if (cached) {
      this.images.delete(id)
      this.images.set(id, cached)
      return Promise.resolve(cached)
    }
    const pending = this.pending.get(id)
    if (pending) return pending
    const task = this.read(id).finally(() => this.pending.delete(id))
    this.pending.set(id, task)
    return task
  }

  private async read(id: string) {
    if (!this.state.library) await this.refresh()
    const library = this.state.library
    if (!library) throw new Error('媒体配置读取失败')
    if (this.active >= library.limits.fetch_parallel) await new Promise<void>(resolve => this.waiters.push(resolve))
    else this.active++
    try {
      if (this.session !== getSession()) throw new Error('session changed')
      const src = await fetchImage(id, library.limits.max_read_bytes)
      if (this.session !== getSession() || this.state.library !== library) return src
      if (this.images.size >= library.limits.cache_entries) this.images.delete(this.images.keys().next().value!)
      this.images.set(id, src)
      return src
    } finally {
      const next = this.waiters.shift()
      if (next) next()
      else this.active--
    }
  }
}

export function mediaStore() {
  const session = getSession()
  if (!session) return null
  let store = stores.get(session)
  if (!store) {
    store = new MediaStore(session)
    stores.set(session, store)
  }
  return store
}
