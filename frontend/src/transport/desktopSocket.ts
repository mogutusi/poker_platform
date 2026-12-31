import { bytesToHex, randomIv } from '@/crypto'
import { desktopRuntime } from './desktop'

function base64(bytes: Uint8Array): string {
  let text = ''
  for (let i = 0; i < bytes.length; i += 8192) {
    text += String.fromCharCode(...bytes.subarray(i, i + 8192))
  }
  return btoa(text)
}

/** 只转运二进制帧。握手、序号、重连和账号顶替仍由 ws.ts 统一处理。 */
export class DesktopSocket {
  readyState: number = WebSocket.CONNECTING
  onmessage?: (event: { data: ArrayBuffer }) => void
  onclose?: (event: { code: number }) => void
  private readonly generation = bytesToHex(randomIv())
  private readonly runtime = desktopRuntime()
  private unsubscribe?: () => void
  private pending = Promise.resolve()
  private static drain = Promise.resolve()

  constructor() {
    void this.connect().catch(() => this.close(1011))
  }

  private async connect() {
    const { Call, Events } = await this.runtime
    await DesktopSocket.drain
    if (this.readyState === WebSocket.CLOSED) return
    // 挑战帧可能早于 Connect 返回。先订阅，且只收这一代连接的消息。
    this.unsubscribe = Events.On('poker:ws', ({ data }) => {
      if (data?.generation !== this.generation || this.readyState === WebSocket.CLOSED) return
      if (typeof data.code === 'number' && data.code) return this.finish(data.code)
      if (this.readyState === WebSocket.CLOSING) return
      if (typeof data.frame !== 'string') return this.close(1011)
      let bytes: Uint8Array<ArrayBuffer>
      try {
        bytes = Uint8Array.from(atob(data.frame), c => c.charCodeAt(0))
      } catch {
        return this.close(1011)
      }
      this.readyState = WebSocket.OPEN
      this.onmessage?.({ data: bytes.buffer })
    })
    const ok = await Call.ByName<boolean>('main.Client.Connect', this.generation)
    if (!ok) this.close(1011)
    else if (this.readyState === WebSocket.CONNECTING) this.readyState = WebSocket.OPEN
  }

  send(bytes: Uint8Array) {
    if (this.readyState !== WebSocket.OPEN) throw new Error('ws not connected')
    const frame = base64(bytes)
    // IPC 调用可以并发返回。逐次确认发送，失败只断线，不把旧指令带入新连接。
    this.pending = this.pending.then(async () => {
      const { Call } = await this.runtime
      if (this.readyState === WebSocket.CLOSED) return
      if (!await Call.ByName<boolean>('main.Client.Send', this.generation, frame)) this.close(1011)
    }).catch(() => this.close(1011))
  }

  private finish(code: number) {
    this.readyState = WebSocket.CLOSED
    this.unsubscribe?.()
    this.unsubscribe = undefined
    this.onclose?.({ code })
  }

  close(code = 1000) {
    if (this.readyState === WebSocket.CLOSED) return
    if (!this.unsubscribe) return this.finish(code)
    // 离桌时页面会紧接着 send(leave_room) 就 close。正常关闭先排空队列，
    // 大厅的新 Connect 等旧连接退出，不能让它抢先顶掉最后一帧。
    if (code === 1000 && this.readyState === WebSocket.OPEN) {
      this.readyState = WebSocket.CLOSING
      DesktopSocket.drain = this.pending.then(() => this.shutdown(code))
      return
    }
    void this.shutdown(code)
  }

  private async shutdown(code: number) {
    if (this.readyState === WebSocket.CLOSED) return
    this.finish(code)
    try {
      const { Call } = await this.runtime
      await Call.ByName('main.Client.Disconnect', this.generation, code)
    } catch { /* 连接已释放或运行时已退出 */ }
  }
}
