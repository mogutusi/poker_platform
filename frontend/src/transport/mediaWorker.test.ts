import { afterEach, expect, it, vi } from 'vitest'
import { bytesToHex, hexToBytes, openFrame, sealFrame, utf8ToBytes } from '@/crypto'
import type { MediaJob } from './mediaFrame'
import { mediaFrame } from './mediaWorker'
import { postSealed } from './rest'
import { endSession, startSession } from './session'

const login = () => startSession({
  sessionId: 'local-user', sessionToken: new Uint8Array(32), rotateHint: false, expiresAt: 1e12,
})

class FakeWorker {
  static active: FakeWorker
  jobs: MediaJob[] = []
  terminate = vi.fn()
  onmessage!: (event: { data: object }) => void
  onerror!: (event: { preventDefault: () => void }) => void
  constructor() { FakeWorker.active = this }
  postMessage(job: MediaJob) { this.jobs.push(job) }
}

afterEach(() => {
  endSession()
  vi.unstubAllGlobals()
})

it('并发读图按请求序号返回，工作线程只收到当前帧的派生密钥', async () => {
  vi.stubGlobal('Worker', FakeWorker)
  const session = login()
  const first = mediaFrame(session, 1n, '/media/read', { frame: 'a' })
  const second = mediaFrame(session, 2n, '/media/read', { frame: 'b' })
  const worker = FakeWorker.active
  expect(worker.jobs[0]).toEqual({ sid: session.sessionId, data: { frame: 'a' }, seq: 1n,
    keys: session.rest, path: '/media/read' })
  worker.onmessage({ data: { seq: 2n, value: { id: 'second' } } })
  worker.onmessage({ data: { seq: 1n, value: { id: 'first' } } })
  expect(await Promise.all([first, second])).toEqual([{ id: 'first' }, { id: 'second' }])
})

it('换号时终止工作线程，前一账号尚未封装的上传不会被发出', async () => {
  const fetch = vi.fn()
  vi.stubGlobal('fetch', fetch)
  vi.stubGlobal('Worker', FakeWorker)
  login()
  const pending = postSealed('/media/upload', { data: 'test' })
  const old = FakeWorker.active
  login()
  expect(old.terminate).toHaveBeenCalledOnce()
  await expect(pending).rejects.toThrow('session changed')
  expect(fetch).not.toHaveBeenCalled()
})

it('工作线程加载失败时仅回退本地计算，沿用原序号且只提交一次', async () => {
  vi.stubGlobal('Worker', FakeWorker)
  const session = login()
  const reply = { protocol: 'rest-v1', role: 'server', sid: session.sessionId,
    route: 'POST /media/upload', data: { id: 'test' } }
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({
    frame: bytesToHex(sealFrame(session.rest, 1n, utf8ToBytes(JSON.stringify(reply)))),
  }))
  vi.stubGlobal('fetch', fetch)
  const pending = postSealed('/media/upload', { data: 'test' })
  FakeWorker.active.onerror({ preventDefault: vi.fn() })
  await expect(pending).resolves.toEqual(reply.data)
  expect(fetch).toHaveBeenCalledOnce()
  const { frame } = JSON.parse(fetch.mock.calls[0][1].body)
  expect(openFrame(session.rest, hexToBytes(frame)).seq).toBe(1n)
})

it('本地处理大型 WebP 帧并逐字节校验返回，错误路径或请求序号均拒绝', async () => {
  const { readFileSync } = await import('node:fs')
  const data = readFileSync('public/memes/e-wu.webp').toString('base64')
  const session = login()
  const upload = await mediaFrame(session, 1n, '/media/upload', { data }) as { frame: string }
  const raw = openFrame(session.rest, hexToBytes(upload.frame))
  expect(JSON.parse(new TextDecoder().decode(raw.plaintext)).data.data === data).toBe(true)
  const reply = { protocol: 'rest-v1', role: 'server', sid: session.sessionId,
    route: 'POST /media/read', data: { id: 'test', data } }
  const frame = bytesToHex(sealFrame(session.rest, 2n, utf8ToBytes(JSON.stringify(reply))))
  const loaded = await mediaFrame(session, 2n, '/media/read', { frame }) as { data: string }
  expect(loaded.data === data).toBe(true)
  await expect(mediaFrame(session, 3n, '/media/read', { frame })).rejects.toThrow()
  await expect(mediaFrame(session, 1n, '/media/read', upload)).rejects.toThrow()
}, 15000)
