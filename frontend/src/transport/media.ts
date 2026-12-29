import { postSealed, RestError } from './rest'

export type MediaKind = 'avatar' | 'emote'

// 须与 /media/library 返回的配置同步。客户端不自行假定缺失的业务上限。
const fields = [
  'max_upload_bytes', 'max_output_bytes', 'max_read_bytes', 'static_bytes',
  'max_side', 'max_frames', 'min_frame_ms', 'max_duration_ms', 'max_total_pixels',
  'max_source_bytes', 'max_source_side', 'max_source_pixels', 'avatar_side', 'emote_side',
  'max_favorites', 'max_emotes', 'max_avatars', 'refresh_seconds', 'cache_entries',
  'fetch_parallel', 'page_size',
] as const
export type MediaLimits = Record<typeof fields[number], number> & {
  webp_quality_steps: number[]
  webp_scale_step: number
}

export interface MediaLibrary {
  avatars: { nickname: string; id: string }[]
  avatar: string | null
  emotes: { id: string; mine: boolean }[]
  favorites: string[]
  quota: number
  limits: MediaLimits
}

export const isEmote = (id: string) => /^m_[a-f0-9]{24}$/.test(id)
export const isAvatar = (id: string) => /^a_[a-f0-9]{24}$/.test(id)

export async function fetchLibrary(): Promise<MediaLibrary> {
  const library = await postSealed<MediaLibrary>('/media/library', {})
  const limits = library.limits
  if (!limits || !fields.every(field => Number.isSafeInteger(limits[field]) && limits[field] > 0) ||
      !Array.isArray(limits.webp_quality_steps) || !limits.webp_quality_steps.length ||
      !limits.webp_quality_steps.every(n => Number.isInteger(n) && n > 0 && n <= 100) ||
      !(limits.webp_scale_step > 0 && limits.webp_scale_step <= 1)) throw new Error('无效的媒体配置')
  return library
}

/** 图片只接受由服务端重新编码的 WebP。绝不把远端字符串直接当成 URL。 */
export async function fetchImage(id: string, maxBytes: number): Promise<string> {
  if (!isEmote(id) && !isAvatar(id)) throw new Error('无效的图片编号')
  const value = await postSealed<{ id: string; data: string }>('/media/read', { id })
  if (value.id !== id || typeof value.data !== 'string' || value.data.length > Math.ceil(maxBytes / 3) * 4 ||
      !/^[A-Za-z0-9+/]+={0,2}$/.test(value.data)) throw new Error('无效的图片')
  const raw = atob(value.data)
  if (raw.length > maxBytes || !raw.startsWith('RIFF') || raw.slice(8, 12) !== 'WEBP' ||
      !['VP8 ', 'VP8L', 'VP8X'].includes(raw.slice(12, 16))) throw new Error('图片格式有误')
  return 'data:image/webp;base64,' + value.data
}

export function uploadMedia(kind: MediaKind, data: string): Promise<{ id: string }> {
  return postSealed('/media/upload', { kind, data })
}

type Result = { status: 'ok' }
export const clearAvatar = () => postSealed<Result>('/media/clear-avatar', {})
export const deleteEmote = (id: string) => postSealed<Result>('/media/delete', { id })
export const setFavorite = (id: string, favorite: boolean) => postSealed<Result>('/media/favorite', { id, favorite })

export function mediaError(err: unknown): string {
  if (err instanceof RestError) {
    switch (err.status) {
      case 400: case 422: return '图片格式或内容不符合要求，请换一张图片。'
      case 413: return '图片过大或动画过长，请缩小尺寸、减少帧数或缩短时长。'
      case 401: return '会话已过期，请重新登录。'
      case 403: return '只能删除自己上传的表情。'
      case 404: return '图片已不存在，请刷新表情库。'
      case 409: return '已达到数量上限，请先删除部分作品或取消收藏。'
      case 429: return '操作频繁，请稍后再试。'
    }
  }
  return '暂时无法确认操作结果，请刷新后再试。'
}
