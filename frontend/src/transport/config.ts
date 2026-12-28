// 后端地址。默认 dev 的 localhost:8000,可用 NEXT_PUBLIC_API_URL 覆盖(见 docs/dev.md)。

export const API_BASE_URL = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000'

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
