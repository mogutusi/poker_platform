import { afterEach, expect, it, vi } from 'vitest'
import { checkImageHeader, prepareImage } from './mediaImage'
import { limits } from './mediaFixture.testdata'

function png(width = 480, height = 360) {
  const header = new ArrayBuffer(40)
  const view = new DataView(header)
  view.setUint32(0, 0x89504e47)
  view.setUint32(4, 0x0d0a1a0a)
  view.setUint32(12, 0x49484452)
  view.setUint32(16, width)
  view.setUint32(20, height)
  return header
}

afterEach(() => { vi.unstubAllGlobals() })

it('禁止不支持的格式、伪造 MIME、超大像素图和超大源文件进入解码', async () => {
  expect(() => checkImageHeader(png(), 'image/svg+xml', 'avatar', limits)).toThrow()
  expect(() => checkImageHeader(png(), 'image/jpeg', 'emote', limits)).toThrow()
  expect(() => checkImageHeader(png(8192, 8192), 'image/png', 'emote', limits)).toThrow()
  expect(() => checkImageHeader(png(4, 0), 'image/png', 'emote', limits)).toThrow()
  const huge = { size: 9 * 1024 * 1024 } as File
  await expect(prepareImage(huge, 'avatar', limits)).rejects.toThrow(/8 MiB/)
})

it.each(['avatar', 'emote'] as const)('只上传重新编码的 %s，过大时逐步降低编码质量', async kind => {
  const drawImage = vi.fn()
  const image = { width: 480, height: 360, close: vi.fn() }
  const results = [new Uint8Array(limits.static_bytes + 1), 'small']
  const canvas = {
    width: 0, height: 0,
    getContext: () => ({ drawImage }),
    toBlob: vi.fn((done: (blob: Blob) => void) => done(new Blob([results.shift()!], { type: 'image/webp' }))),
  }
  vi.stubGlobal('document', { createElement: () => canvas })
  vi.stubGlobal('createImageBitmap', vi.fn().mockResolvedValue(image))
  const result = await prepareImage(new File([png()], 'image.png', { type: 'image/png' }), kind, limits)
  expect(result).toEqual({ data: btoa('small'), preview: 'data:image/webp;base64,' + btoa('small') })
  expect(canvas.toBlob).toHaveBeenCalledTimes(2)
  expect(image.close).toHaveBeenCalledOnce()
  if (kind === 'avatar') expect(drawImage).toHaveBeenCalledWith(image, 60, 0, 360, 360, 0, 0, 160, 160)
  else expect(drawImage).toHaveBeenCalledWith(image, 0, 0, 256, 192)
})

it('内置最大的 135 帧动画按完整字节上传，头像拒绝动画，遵守服务端帧数和容量限制', async () => {
  const { readFileSync } = await import('node:fs')
  const webp = readFileSync('public/memes/e-wu.webp')
  const file = new File([Uint8Array.from(webp)], 'animation.webp', { type: 'image/webp' })
  const result = await prepareImage(file, 'emote', limits)
  expect(result.data === webp.toString('base64')).toBe(true)
  await expect(prepareImage(file, 'avatar', limits)).rejects.toThrow(/静态/)
  await expect(prepareImage(file, 'emote', { ...limits, max_frames: 134 })).rejects.toThrow(/帧/)
  await expect(prepareImage(file, 'emote', { ...limits, max_duration_ms: 1000 })).rejects.toThrow(/动画/)
  await expect(prepareImage(file, 'emote', { ...limits, max_upload_bytes: 4096 })).rejects.toThrow(/4 KiB/)
})

it.each(['image/gif', '', 'application/octet-stream'])('动态 WebP 被保存为 .gif，类型为 "%s" 时按真实格式预览', async type => {
  const { readFileSync } = await import('node:fs')
  const webp = readFileSync('public/memes/e-wu.webp')
  const file = new File([Uint8Array.from(webp)], 'animation.gif', { type })
  const result = await prepareImage(file, 'emote', limits)
  expect(result.data === webp.toString('base64')).toBe(true)
  expect(result.preview === 'data:image/webp;base64,' + result.data).toBe(true)
  await expect(prepareImage(file, 'avatar', limits)).rejects.toThrow(/静态/)
  await expect(prepareImage(file, 'emote', { ...limits, max_frames: 134 })).rejects.toThrow(/帧/)
  await expect(prepareImage(file, 'emote', { ...limits, max_upload_bytes: 4096 })).rejects.toThrow(/4 KiB/)
})

it('动图格式兼容不接受截断数据、无关类型或伪装成动图的静态文件', async () => {
  const { readFileSync } = await import('node:fs')
  const webp = Uint8Array.from(readFileSync('public/memes/e-wu.webp'))
  expect(() => checkImageHeader(webp.buffer, 'image/svg+xml', 'emote', limits)).toThrow()
  expect(() => checkImageHeader(webp.slice(0, 30).buffer, 'image/gif', 'emote', limits)).toThrow()
  expect(() => checkImageHeader(png(), 'image/gif', 'emote', limits)).toThrow()
})

it('GIF 支持表情上传，静态头像仍不允许 GIF', async () => {
  const data = 'R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw=='
  const file = new File([Uint8Array.from(Buffer.from(data, 'base64'))], 'a.gif', { type: 'image/gif' })
  expect(await prepareImage(file, 'emote', limits)).toEqual({ data, preview: 'data:image/gif;base64,' + data })
  const renamed = new File([file], 'animation.webp', { type: 'image/webp' })
  expect(await prepareImage(renamed, 'emote', limits)).toEqual({ data, preview: 'data:image/gif;base64,' + data })
  await expect(prepareImage(file, 'avatar', limits)).rejects.toThrow()
})
