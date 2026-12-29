// ws 连接复用的单测。
//
// 钉住的是一条「错了不会报错、只会莫名其妙掉线」的规则:同一 sid 只能有一条 ws。
// 大厅先连上、进牌桌再连一次的话,服务器会把第二条当成「账号在别处登录」而顶掉第一条,
// 表现是刚进牌桌就被踢回登录页——从代码上完全看不出来,所以必须有测试守着。

import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ConnectionState } from './ws'

import { bytesToHex, createWsProof, openFrame } from '@/crypto'
import { getSession, startSession } from './session'

const token = Uint8Array.from({ length: 32 }, (_, i) => i)
const challenge = Uint8Array.from({ length: 32 }, (_, i) => i + 32)

function login(sessionId = 'sid-1') {
  return startSession({ sessionId, sessionToken: token, expiresAt: 1e12, rotateHint: false })
}

vi.mock('./config', () => ({ wsUrl: (sid: string) => `ws://test/ws?sid=${sid}` }))

/** 记下每次 new WebSocket,用来断言「到底开了几条」。 */
const opened: FakeWebSocket[] = []

class FakeWebSocket {
  static readonly CONNECTING = 0
  static readonly OPEN = 1
  static readonly CLOSING = 2
  static readonly CLOSED = 3

  readyState = FakeWebSocket.CONNECTING
  binaryType = ''
  onopen: (() => void) | null = null
  onmessage: ((ev: MessageEvent) => void) | null = null
  onclose: ((ev: CloseEvent) => void) | null = null
  onerror: (() => void) | null = null

  constructor(readonly url: string) {
    opened.push(this)
  }

  sent: Uint8Array[] = []

  send(frame: Uint8Array): void {
    this.sent.push(frame)
  }

  receive(bytes: Uint8Array): void {
    this.onmessage?.({ data: Uint8Array.from(bytes).buffer } as MessageEvent)
  }

  openTransport(): void {
    this.readyState = FakeWebSocket.OPEN
    this.onopen?.()
  }

  accept(): void {
    this.openTransport()
    this.receive(challenge)
    const expected = createWsProof(token, getSession()!.sessionId, challenge, this.sent[0].slice(0, 16))
    expect(this.sent[0]).toEqual(expected.response)
    this.receive(expected.ready)
  }

  close(): void {
    this.readyState = FakeWebSocket.CLOSED
  }
}

vi.stubGlobal('WebSocket', FakeWebSocket)

const { connect, disconnect, connectionState, send } = await import('./ws')

beforeEach(() => {
  disconnect()
  opened.length = 0
  login()
})

describe('connect', () => {
  it('切到新连接之后，旧连接迟来的关闭消息不能清掉当前连接', () => {
    connect({ onMessage: () => {} })
    opened[0].accept()
    disconnect()
    const onAuthLost = vi.fn()
    connect({ onMessage: () => {}, onAuthLost })
    opened[1].accept()
    opened[0].onclose?.({ code: 4409 } as CloseEvent)
    expect(onAuthLost).not.toHaveBeenCalled()
    expect(connectionState()).toBe('open')
    connect({ onMessage: () => {} })
    expect(opened).toHaveLength(2)
  })

  it('退避期间接手连接不会触发第二次重连', () => {
    vi.useFakeTimers()
    try {
      connect({ onMessage: () => {} })
      opened[0].accept()
      opened[0].onclose?.({ code: 1006 } as CloseEvent)
      connect({ onMessage: () => {} })
      opened[1].accept()
      vi.advanceTimersByTime(5000)
      expect(opened).toHaveLength(2)
      expect(connectionState()).toBe('open')
    } finally {
      vi.useRealTimers()
    }
  })

  it('第一次调用开一条连接', () => {
    connect({ onMessage: () => {} })
    expect(opened).toHaveLength(1)
    expect(opened[0].url).toBe('ws://test/ws?sid=sid-1')
  })

  it('已经连上时再 connect 不开第二条,而是接手现有这条', () => {
    connect({ onMessage: () => {} })
    opened[0].accept()

    connect({ onMessage: () => {} })

    // 开了第二条就等于让服务器把自己顶下线。
    expect(opened).toHaveLength(1)
  })

  it('接手时立刻把 open 状态交给新调用方,否则它的 join_room 永远发不出去', () => {
    connect({ onMessage: () => {} })
    opened[0].accept()

    const states: ConnectionState[] = []
    connect({ onMessage: () => {}, onStateChange: (s) => states.push(s) })

    expect(states).toEqual(['open'])
  })

  it('握手还没完成时再 connect 也复用;稍后的 onopen 通知的是新调用方', () => {
    connect({ onMessage: () => {} })

    const states: ConnectionState[] = []
    connect({ onMessage: () => {}, onStateChange: (s) => states.push(s) })
    expect(opened).toHaveLength(1)
    expect(states).toEqual(['connecting'])

    opened[0].accept()
    expect(states).toEqual(['connecting', 'open'])
  })

  it('断开之后再 connect 才重新开一条', () => {
    connect({ onMessage: () => {} })
    opened[0].accept()
    disconnect()
    expect(connectionState()).toBe('closed')

    connect({ onMessage: () => {} })
    expect(opened).toHaveLength(2)
  })
})

describe('WS 持钥握手', () => {
  it('与 Python 的挑战响应、服务端确认向量一致', () => {
    const nonce = Uint8Array.from({ length: 16 }, (_, i) => i + 64)
    const { response, ready } = createWsProof(token, 'sid-1', challenge, nonce)
    expect(bytesToHex(response)).toBe('404142434445464748494a4b4c4d4e4fc05aa06ab43ee36b4e24f838980f26c41e2db8cdd687decf5f21cab46c9cc158')
    expect(bytesToHex(ready)).toBe('66ca481bd7c3f0fb2bffc3bb3bdeeb51db2651f102a3c8e19534d62c59f54ef0')
  })

  it('收到并验证服务端确认之后才允许投命令，握手不占业务序号，重连继续计数', () => {
    const onMessage = vi.fn()
    connect({ onMessage })
    const ws = opened[0]
    ws.openTransport()
    expect(connectionState()).toBe('connecting')
    expect(() => send({ type: 'leave_room' })).toThrow('ws not connected')
    ws.receive(challenge)
    expect(ws.sent).toHaveLength(1)
    expect(() => send({ type: 'leave_room' })).toThrow('ws not connected')
    const proof = createWsProof(token, 'sid-1', challenge, ws.sent[0].slice(0, 16))
    ws.receive(proof.ready)
    expect(connectionState()).toBe('open')
    expect(onMessage).not.toHaveBeenCalled()
    send({ type: 'leave_room' })
    expect(openFrame(getSession()!.ws, ws.sent[1]).seq).toEqual(1n)
    disconnect()
    connect({ onMessage })
    opened[1].accept()
    send({ type: 'leave_room' })
    expect(openFrame(getSession()!.ws, opened[1].sent[1]).seq).toEqual(2n)
  })

  it('服务端确认无效时清理会话，不进入 open', () => {
    const onAuthLost = vi.fn()
    const onMessage = vi.fn()
    connect({ onMessage, onAuthLost })
    opened[0].openTransport()
    opened[0].receive(challenge)
    opened[0].receive(new Uint8Array(32))
    expect(connectionState()).toBe('closed')
    expect(getSession()).toBeNull()
    expect(onAuthLost).toHaveBeenCalledWith('expired')
    expect(onMessage).not.toHaveBeenCalled()
  })

  it('切换登录会话时替换旧连接，迟到的认证失败不能清掉新会话', () => {
    const onAuthLost = vi.fn()
    connect({ onMessage: () => {}, onAuthLost })
    opened[0].accept()
    const current = login('sid-2')
    expect(() => send({ type: 'leave_room' })).toThrow('ws not connected')
    connect({ onMessage: () => {}, onAuthLost })
    opened[1].accept()
    opened[0].onclose?.({ code: 4401 } as CloseEvent)
    expect(onAuthLost).not.toHaveBeenCalled()
    expect(getSession()).toBe(current)
    expect(connectionState()).toBe('open')
  })

  it('握手超时关闭底层连接，不发送命令', () => {
    vi.useFakeTimers()
    try {
      connect({ onMessage: () => {} })
      opened[0].openTransport()
      vi.advanceTimersByTime(15_001)
      expect(opened[0].readyState).toBe(FakeWebSocket.CLOSED)
      expect(opened[0].sent).toHaveLength(0)
    } finally {
      vi.useRealTimers()
    }
  })
})
