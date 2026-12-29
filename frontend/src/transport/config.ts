// 部署时默认使用页面来源，让浏览器经同一入口访问页面、REST 和 WS。
export function resolveApiUrl(explicit: string | undefined, origin: string | undefined, production: boolean) {
  const configured = explicit?.trim().replace(/\/+$/, '')
  if (configured) return configured
  if (origin && (production || origin.startsWith('https://'))) return origin
  return 'http://localhost:8000'
}

export const API_BASE_URL = resolveApiUrl(
  process.env.NEXT_PUBLIC_API_URL,
  typeof window === 'undefined' ? undefined : window.location?.origin,
  process.env.NODE_ENV === 'production',
)

/** 把 http(s) 基址换成 ws(s),ws 端点与 REST 同源。 */
export function wsUrl(sessionId: string): string {
  const base = API_BASE_URL.replace(/^http/, 'ws')
  return `${base}/ws?sid=${encodeURIComponent(sessionId)}`
}

/** 只开一张桌(0116):大厅只进这一张。与后端 ONLY_ROOM 一致,默认 dev;可用 NEXT_PUBLIC_TABLE 覆盖。 */
export const TABLE_ROOM = process.env.NEXT_PUBLIC_TABLE || 'dev'

/** 桌子在界面上显示的名字(0128):内部名还是 dev(服务器、历史记录都用它),只是显示成「群u桌」。 */
export const TABLE_LABEL = process.env.NEXT_PUBLIC_TABLE_LABEL || '群u桌'

/** 房间内部名 → 界面上显示的名字:那张桌显示 TABLE_LABEL,别的(测试开的房)原样。 */
export function roomLabel(room: string | null | undefined): string {
  if (!room) return ''
  return room === TABLE_ROOM ? TABLE_LABEL : room
}
