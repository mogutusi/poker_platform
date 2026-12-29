import type { ChannelKeys } from '@/crypto'
import { openRestResponse, restRequest } from './envelopes'

export interface MediaJob {
  seq: bigint
  sid: string
  keys: ChannelKeys
  path: '/media/upload' | '/media/read'
  data: unknown
}

/** 工作线程只计算当前帧，网络请求、会话和序号分配都归主线程。 */
export function processMediaFrame(job: MediaJob) {
  const { keys, sid, seq, path, data } = job
  if (path === '/media/upload') return restRequest(keys, sid, seq, path, data).body
  return openRestResponse(keys, sid, seq, path, data)
}
