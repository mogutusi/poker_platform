import type { MediaKind, MediaLimits } from '@/transport/media'

const invalid = '请选择静态 JPG、PNG 或 WebP 图片。'
const badAnimation = '请选择有效的 GIF 或动态 WebP 表情。'
const staticTypes = ['image/jpeg', 'image/png', 'image/webp']

export const mediaAccept = (kind: MediaKind) =>
  (kind === 'emote' ? [...staticTypes, 'image/gif'] : staticTypes).join(',')

export function sizeLabel(bytes: number) {
  return bytes >= 1024 ** 2 ? (bytes / 1024 ** 2).toFixed(2).replace(/\.?0+$/, '') + ' MiB'
    : Math.ceil(bytes / 1024) + ' KiB'
}

function checkSize(width: number, height: number, limits: MediaLimits, animation = false) {
  if (!width || !height) throw new Error(invalid)
  const side = animation ? limits.max_side : limits.max_source_side
  const pixels = animation ? limits.max_total_pixels : limits.max_source_pixels
  if (width > side || height > side || width * height > pixels) {
    throw new Error('原图像素过多，请先缩小图片。')
  }
}

/** 在浏览器渲染本地动画预览之前检查尺寸、帧数与时长。服务器仍会独立解码并检验每一帧。 */
function animationBudget(width: number, height: number, limits: MediaLimits) {
  checkSize(width, height, limits, true)
  let count = 0
  let duration = 0
  return {
    frame(left: number, top: number, w: number, h: number, delay: number) {
      if (!w || !h || left + w > width || top + h > height) throw new Error(badAnimation)
      duration += Math.max(limits.min_frame_ms, delay)
      count++
      if (count > limits.max_frames || count * width * height > limits.max_total_pixels ||
          duration > limits.max_duration_ms) throw new Error('动画过长或帧数过多，请先压缩。')
    },
    done() {
      if (!count) throw new Error(badAnimation)
    },
  }
}

function checkGif(view: DataView, limits: MediaLimits) {
  const u8 = (i: number) => view.getUint8(i)
  const u16 = (i: number) => view.getUint16(i, true)
  const paletteBytes = (flags: number) => (flags & 0x80) ? 3 * (2 << (flags & 7)) : 0
  const budget = animationBudget(u16(6), u16(8), limits)
  let i = 13 + paletteBytes(u8(10))
  let delay = 0
  while (i < view.byteLength) {
    const tag = u8(i++)
    if (tag === 0x3b) return budget.done()
    if (tag === 0x21 && i < view.byteLength) {
      if (u8(i++) === 0xf9 && i + 6 <= view.byteLength && u8(i) === 4) delay = 10 * u16(i + 2)
    } else if (tag === 0x2c && i + 10 <= view.byteLength) {
      budget.frame(u16(i), u16(i + 2), u16(i + 4), u16(i + 6), delay)
      i += 10 + paletteBytes(u8(i + 8))
      delay = 0
    } else throw new Error(badAnimation)
    // 跳过以长度开头、零长度结尾的数据块。压缩数据本身也可能出现分隔符。
    while (i < view.byteLength && u8(i)) i += 1 + u8(i)
    i++
  }
  throw new Error(badAnimation)
}

function checkAnimatedWebP(view: DataView, limits: MediaLimits) {
  const u24 = (i: number) => view.getUint16(i, true) + (view.getUint8(i + 2) << 16)
  const budget = animationBudget(1 + u24(24), 1 + u24(27), limits)
  for (let i = 12; i + 8 <= view.byteLength;) {
    const len = view.getUint32(i + 4, true)
    if (i + 8 + len > view.byteLength) throw new Error(badAnimation)
    if (view.getUint32(i) === 0x414e4d46) { // ANMF
      if (len < 16) throw new Error(badAnimation)
      budget.frame(u24(i + 8) * 2, u24(i + 11) * 2, 1 + u24(i + 14), 1 + u24(i + 17), u24(i + 20))
    }
    i += 8 + len + (len & 1)
  }
  budget.done()
}

/** 动画和 GIF 返回实际 MIME 并保持原始字节，避免 canvas 只保留首帧。其余图片重新编码。 */
export function checkImageHeader(bytes: ArrayBuffer, mime: string, kind: MediaKind, limits: MediaLimits) {
  const view = new DataView(bytes)
  if (view.byteLength < 30) throw new Error(invalid)
  const u32 = (offset: number) => view.getUint32(offset)
  const webp = u32(0) === 0x52494646 && u32(8) === 0x57454250
  const gif = u32(0) === 0x47494638 && [0x3761, 0x3961].includes(view.getUint16(4))
  if (gif || (webp && u32(12) === 0x56503858 && (view.getUint8(20) & 2))) {
    if (kind !== 'emote') throw new Error(invalid)
    // 部分聊天软件将动态 WebP 存为 .gif，系统会据此误报类型或留空。
    // 仅对这两种动图兼容此情况，实际格式和预览 MIME 都由文件内容决定。
    if (!['image/gif', 'image/webp', '', 'application/octet-stream'].includes(mime)) throw new Error(badAnimation)
    if (view.byteLength > limits.max_upload_bytes) throw new Error('动图不能超过 ' + sizeLabel(limits.max_upload_bytes) + '。')
    if (gif) checkGif(view, limits)
    else checkAnimatedWebP(view, limits)
    return gif ? 'image/gif' : 'image/webp'
  }
  if (mime === 'image/png' && u32(0) === 0x89504e47 && u32(4) === 0x0d0a1a0a && u32(12) === 0x49484452) {
    checkSize(u32(16), u32(20), limits)
    for (let i = 8; i + 12 <= bytes.byteLength; i += 12 + u32(i)) {
      if (u32(i + 4) === 0x6163544c) throw new Error(invalid) // APNG acTL
      if (u32(i + 4) === 0x49444154) break // IDAT
    }
    return 'compress'
  }
  if (mime === 'image/webp' && webp) {
    const tag = String.fromCharCode(...new Uint8Array(bytes, 12, 4))
    if (tag === 'VP8X') {
      const u24 = (i: number) => view.getUint16(i, true) + (view.getUint8(i + 2) << 16)
      checkSize(1 + u24(24), 1 + u24(27), limits)
    } else if (tag === 'VP8 ') {
      checkSize(view.getUint16(26, true) & 0x3fff, view.getUint16(28, true) & 0x3fff, limits)
    } else if (tag === 'VP8L') {
      const dims = view.getUint32(21, true)
      checkSize(1 + (dims & 0x3fff), 1 + ((dims >>> 14) & 0x3fff), limits)
    } else throw new Error(invalid)
    return 'compress'
  }
  if (mime === 'image/jpeg' && view.getUint16(0) === 0xffd8) {
    for (let i = 2; i + 9 <= bytes.byteLength && view.getUint8(i) === 0xff;) {
      const marker = view.getUint8(i + 1)
      if (marker === 0xff) { i++; continue }
      if ([0xc0, 0xc1, 0xc2].includes(marker)) {
        checkSize(view.getUint16(i + 7), view.getUint16(i + 5), limits)
        return 'compress'
      }
      if (marker === 0xda || marker === 0xd9) break
      i += 2 + view.getUint16(i + 2)
    }
  }
  throw new Error(kind === 'avatar' ? invalid : '请选择 JPG、PNG、WebP 或 GIF 表情。')
}

function encode(canvas: HTMLCanvasElement, type: string, quality: number) {
  return new Promise<Blob>((resolve, reject) => {
    canvas.toBlob(blob => blob ? resolve(blob) : reject(new Error(invalid)), type, quality)
  })
}

function prepared(bytes: ArrayBuffer, mime: string) {
  // 避免对几百 KiB 的动图展开数组触发浏览器实参个数上限。
  const source = new Uint8Array(bytes)
  let raw = ''
  const chunk = 8192
  for (let i = 0; i < source.length; i += chunk) raw += String.fromCharCode(...source.subarray(i, i + chunk))
  const data = btoa(raw)
  return { data, preview: 'data:' + mime + ';base64,' + data }
}

export async function prepareImage(file: File, kind: MediaKind, limits: MediaLimits) {
  if (file.size > limits.max_source_bytes) throw new Error('原图不能超过 ' + sizeLabel(limits.max_source_bytes) + '。')
  const bytes = await file.arrayBuffer()
  const format = checkImageHeader(bytes, file.type, kind, limits)
  if (format !== 'compress') return prepared(bytes, format)
  const image = await createImageBitmap(file).catch(() => { throw new Error(invalid) })
  try {
    checkSize(image.width, image.height, limits)
    const canvas = document.createElement('canvas')
    const ctx = canvas.getContext('2d')
    if (!ctx) throw new Error('浏览器无法处理这张图片。')
    const square = kind === 'avatar'
    const side = Math.min(image.width, image.height)
    const ratio = Math.min(1, limits.emote_side / Math.max(image.width, image.height))
    canvas.width = square ? limits.avatar_side : Math.max(1, Math.round(image.width * ratio))
    canvas.height = square ? limits.avatar_side : Math.max(1, Math.round(image.height * ratio))
    if (square) ctx.drawImage(image, (image.width - side) / 2, (image.height - side) / 2, side, side, 0, 0, canvas.width, canvas.height)
    else ctx.drawImage(image, 0, 0, canvas.width, canvas.height)
    let type = 'image/webp'
    for (const quality of limits.webp_quality_steps) {
      let blob = await encode(canvas, type, quality / 100)
      if (type === 'image/webp' && blob.type === 'image/png' && blob.size > limits.static_bytes) {
        type = 'image/jpeg' // 不支持 WebP 编码且 PNG 过大的浏览器
        blob = await encode(canvas, type, quality / 100)
      }
      if (blob.size > limits.static_bytes || !staticTypes.includes(blob.type)) continue
      return prepared(await blob.arrayBuffer(), blob.type)
    }
    throw new Error('压缩后仍超过 ' + sizeLabel(limits.static_bytes) + '，请换一张更简单的图片。')
  } finally {
    image.close()
  }
}
