import { processMediaFrame, type MediaJob } from './mediaFrame'
import type { Session } from './session'

type Waiting = {
  job: MediaJob
  resolve: (value: unknown) => void
  reject: (error: Error) => void
}

/** 同一会话共用一个本地 Worker，只传本次 REST 域密钥。退出时取消排队任务并释放线程。 */
class MediaWorker {
  private worker?: Worker
  private pending = new Map<bigint, Waiting>()

  constructor(signal: AbortSignal) {
    if (typeof Worker === 'undefined') return
    try {
      this.worker = new Worker(new URL('./mediaFrame.worker.ts', import.meta.url))
    } catch {
      return // 浏览器限制 Worker 时在主线程执行同一套校验。
    }
    this.worker.onmessage = ({ data }) => {
      const request = this.pending.get(data.seq)
      if (!request) return
      this.pending.delete(data.seq)
      if (data.failed) request.reject(new Error('invalid media envelope'))
      else request.resolve(data.value)
    }
    this.worker.onerror = event => {
      event.preventDefault()
      this.stop(false)
    }
    this.worker.onmessageerror = () => this.stop(false)
    signal.addEventListener('abort', () => this.stop(true), { once: true })
  }

  private stop(aborted: boolean) {
    this.worker?.terminate()
    this.worker = undefined
    for (const { job, resolve, reject } of this.pending.values()) {
      // 加载或通信失败时仅重做本地计算，网络请求仍只发一次。
      if (aborted) reject(new Error('session changed'))
      else {
        try { resolve(processMediaFrame(job)) }
        catch { reject(new Error('invalid media envelope')) }
      }
    }
    this.pending.clear()
  }

  run(job: MediaJob): Promise<unknown> {
    return new Promise((resolve, reject) => {
      if (!this.worker) return resolve(processMediaFrame(job))
      this.pending.set(job.seq, { job, resolve, reject })
      try { this.worker.postMessage(job) }
      catch { this.stop(false) }
    })
  }
}

const workers = new WeakMap<Session, MediaWorker>()

export function mediaFrame(session: Session, seq: bigint, path: MediaJob['path'], data: unknown): Promise<unknown> {
  if (session.mediaSignal.aborted) return Promise.reject(new Error('session changed'))
  let worker = workers.get(session)
  if (!worker) {
    worker = new MediaWorker(session.mediaSignal)
    workers.set(session, worker)
  }
  return worker.run({ seq, sid: session.sessionId, keys: session.rest, path, data })
}
