import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { mediaStore } from '@/store/media'
import { libraryMemes, MEMES } from '@/utils/memes'
import { clearAvatar, deleteEmote, fetchImage, setFavorite, uploadMedia, type MediaLibrary } from './media'
import { limits } from '@/utils/mediaFixture.testdata'
import { postSealed } from './rest'
import { endSession, startSession } from './session'

vi.mock('./rest', async original => ({ ...(await original<typeof import('./rest')>()), postSealed: vi.fn() }))
const send = vi.mocked(postSealed)
const login = () => startSession({ sessionId: 'test', sessionToken: new Uint8Array(32), expiresAt: 1e12, rotateHint: false })
const id = (value: number) => 'm_' + value.toString(16).padStart(24, '0')
const data = btoa('RIFF0000WEBPVP8 ' + '0'.repeat(30))
const library: MediaLibrary = {
  avatar: null, avatars: [], emotes: [{ id: id(1), mine: true }, { id: id(2), mine: false }],
  favorites: ['nule', id(2), id(99)], quota: 20, limits,
}
beforeEach(() => { login() })
afterEach(() => { endSession(); send.mockReset() })

it('上传和删除只使用本人接口，收藏可指向内置和上传表情', async () => {
  send.mockResolvedValue({ status: 'ok' })
  await uploadMedia('avatar', data)
  await clearAvatar()
  await uploadMedia('emote', data)
  await setFavorite('nule', true)
  await setFavorite(id(1), false)
  await deleteEmote(id(1))
  expect(send.mock.calls).toEqual([
    ['/media/upload', { kind: 'avatar', data }], ['/media/clear-avatar', {}],
    ['/media/upload', { kind: 'emote', data }], ['/media/favorite', { id: 'nule', favorite: true }],
    ['/media/favorite', { id: id(1), favorite: false }], ['/media/delete', { id: id(1) }],
  ])
})

it('公共库包括内置和有效共享作品，收藏排除已删除，断网仍展示全部内置图', () => {
  expect(libraryMemes(library, '全部')).toHaveLength(MEMES.length + 2)
  expect(libraryMemes(library, '我的上传').map(m => m.id)).toEqual([id(1)])
  expect(libraryMemes(library, '收藏').map(m => m.id)).toEqual(['nule', id(2)])
  expect(libraryMemes(undefined, '全部')).toEqual(MEMES)
  expect(libraryMemes(library, '我的上传')[0].src).toBeUndefined()
})

it('仅接受返回编号一致且尺寸受限的 WebP 内容，不渲染远端地址', async () => {
  await expect(fetchImage('https://example.invalid/demo', limits.max_read_bytes)).rejects.toThrow()
  expect(send).not.toHaveBeenCalled()
  for (const value of [
    { id: id(2), data }, { id: id(1), data: 'data:application/octet-stream;base64,' + data },
    { id: id(1), data: btoa('not an image') }, { id: id(1), data: 'A'.repeat(56_000) },
  ]) {
    send.mockResolvedValueOnce(value)
    await expect(fetchImage(id(1), limits.static_bytes)).rejects.toThrow()
  }
  send.mockResolvedValueOnce({ id: id(1), data })
  await expect(fetchImage(id(1), limits.static_bytes)).resolves.toBe('data:image/webp;base64,' + data)
})

it('并发读图最多三张，同一图片去重，旧会话排队任务不可跨账号发送', async () => {
  const store = mediaStore()!
  send.mockResolvedValueOnce(library)
  await store.refresh()
  send.mockClear()
  const gate = Promise.withResolvers<void>()
  send.mockImplementation(async (_, payload) => { await gate.promise; return { ...payload as object, data } })
  const first = store.image(id(1))
  expect(store.image(id(1))).toBe(first)
  const reads = [first, store.image(id(2)), store.image(id(3))]
  const queued = store.image(id(4))
  expect(send).toHaveBeenCalledTimes(3)
  login()
  gate.resolve()
  await expect(queued).rejects.toThrow('session changed')
  await Promise.all(reads)
  expect(send).toHaveBeenCalledTimes(3)
  expect(mediaStore()).not.toBe(store)
  send.mockResolvedValueOnce(library)
  await mediaStore()!.image(id(1))
  expect(send).toHaveBeenCalledTimes(5)
})

it('按最近访问顺序保留 48 张图片，避免跨页无限增长', async () => {
  const store = mediaStore()!
  send.mockResolvedValueOnce(library)
  await store.refresh()
  send.mockClear()
  send.mockImplementation(async (_, payload) => ({ ...payload as object, data }))
  for (let n = 0; n < 48; n++) await store.image(id(n))
  await store.image(id(0))
  await store.image(id(48))
  await store.image(id(0))
  expect(send).toHaveBeenCalledTimes(49)
  await store.image(id(1))
  expect(send).toHaveBeenCalledTimes(50)
})

it('写入后强制刷新清单，较早的请求延迟返回时不会覆盖新收藏', async () => {
  const store = mediaStore()!
  const old = Promise.withResolvers<MediaLibrary>()
  send.mockReturnValueOnce(old.promise).mockResolvedValueOnce(library)
  const pending = store.refresh()
  expect(store.refresh()).toBe(pending)
  await store.refresh(true)
  old.resolve({ ...library, favorites: [] })
  await pending
  expect(store.snapshot().library).toEqual(library)
  expect(send).toHaveBeenCalledTimes(2)
})

it('媒体并发与本地缓存都由服务器下发，缺少限制时禁止自定义图片读取', async () => {
  const store = mediaStore()!
  send.mockResolvedValueOnce({ ...library, limits: undefined })
  await expect(store.image(id(1))).rejects.toThrow(/配置/)
  send.mockResolvedValueOnce({ ...library, limits: { ...limits, fetch_parallel: 1, cache_entries: 1 } })
  await store.refresh()
  send.mockClear()
  send.mockImplementation(async (_, payload) => ({ ...payload as object, data }))
  const reads = [store.image(id(1)), store.image(id(2))]
  expect(send).toHaveBeenCalledOnce()
  await Promise.all(reads)
  expect(send).toHaveBeenCalledTimes(2)
  await store.image(id(1))
  expect(send).toHaveBeenCalledTimes(3)
})
