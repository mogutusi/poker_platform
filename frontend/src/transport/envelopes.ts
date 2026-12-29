/** 浏览器和本地脚本共用同一套登录、REST 信封。调用方只在 open 成功后使用响应。 */
import {
  bytesToHex, deriveLoginKeys, hexToBytes, openFrame, randomIv, sealFrame, sm3, utf8ToBytes,
  type ChannelKeys,
} from '../crypto'

function pack(keys: ChannelKeys, seq: bigint, message: object): Uint8Array {
  return sealFrame(keys, seq, utf8ToBytes(JSON.stringify(message)))
}

function unpack(keys: ChannelKeys, seq: bigint, response: unknown): Record<string, unknown> {
  const frame = (response as { frame?: unknown } | null)?.frame
  if (typeof frame !== 'string' || !/^[a-f0-9]+$/i.test(frame)) throw new Error('invalid envelope')
  const opened = openFrame(keys, hexToBytes(frame))
  if (opened.seq !== seq) throw new Error('unexpected response sequence')
  const body = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(opened.plaintext))
  if (!body || typeof body !== 'object' || Array.isArray(body)) throw new Error('invalid message')
  return body
}

export function loginRequest(name: string, password: string, key: Uint8Array) {
  const ts = Math.floor(Date.now() / 1000)
  const nonce = bytesToHex(randomIv())
  const route = 'POST /user/login'
  const frame = pack(deriveLoginKeys(key, 'client'), 1n, {
    protocol: 'login-v1', role: 'client', route, name, ts, client_nonce: nonce, password,
  })
  const digest = bytesToHex(sm3(frame))
  const replyKeys = deriveLoginKeys(key, 'server')
  return {
    body: { name, frame: bytesToHex(frame) },
    open(response: unknown) {
      const body = unpack(replyKeys, 1n, response)
      const { session_id, session_token, exp, rotate, issued_at, max_skew_s, confirm_by } = body
      const { absolute_exp, idle_seconds, activity_interval_seconds } = body
      const now = Date.now() / 1000
      if (body.protocol !== 'login-v1' || body.role !== 'server' || body.route !== route ||
          body.name !== name || body.client_nonce !== nonce || body.ts !== ts || body.request_hash !== digest ||
          typeof max_skew_s !== 'number' || !Number.isInteger(max_skew_s) || max_skew_s < 1 || max_skew_s > 3600 ||
          typeof issued_at !== 'number' || !Number.isFinite(issued_at) || Math.abs(issued_at - ts) > max_skew_s ||
          typeof confirm_by !== 'number' || !Number.isFinite(confirm_by) ||
          now < ts || now - ts >= confirm_by - issued_at ||
          typeof exp !== 'number' || !Number.isFinite(exp) || exp < confirm_by || exp <= now ||
          typeof absolute_exp !== 'number' || !Number.isFinite(absolute_exp) || absolute_exp < exp ||
          typeof idle_seconds !== 'number' || !Number.isSafeInteger(idle_seconds) || idle_seconds < 1 ||
          typeof activity_interval_seconds !== 'number' || !Number.isSafeInteger(activity_interval_seconds) ||
          activity_interval_seconds < 1 || activity_interval_seconds >= idle_seconds ||
          exp !== issued_at + idle_seconds ||
          typeof session_id !== 'string' || !/^[A-Za-z0-9_-]{22}$/.test(session_id) ||
          typeof session_token !== 'string' || !/^[0-9a-f]{64}$/.test(session_token) ||
          typeof rotate !== 'boolean') {
        throw new Error('invalid login response')
      }
      return { session_id, session_token, exp, rotate, policy: { absolute_exp, idle_seconds, activity_interval_seconds } }
    },
  }
}

export function restRequest(keys: ChannelKeys, sid: string, seq: bigint, path: string, data: unknown) {
  const route = `POST ${path}`
  const frame = pack(keys, seq, { protocol: 'rest-v1', role: 'client', route, sid, data })
  return {
    body: { sid, frame: bytesToHex(frame) },
    open<T>(response: unknown): T {
      return openRestResponse(keys, sid, seq, path, response)
    },
  }
}

/** 小报文和大图走相同的协议、方向、路径、身份和请求序号校验。 */
export function openRestResponse<T>(keys: ChannelKeys, sid: string, seq: bigint, path: string, response: unknown): T {
  const body = unpack(keys, seq, response)
  if (body.protocol !== 'rest-v1' || body.role !== 'server' || body.route !== `POST ${path}` || body.sid !== sid ||
      !body.data || typeof body.data !== 'object' || Array.isArray(body.data)) {
    throw new Error('unexpected REST response')
  }
  return body.data as T
}
