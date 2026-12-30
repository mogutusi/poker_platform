import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import vectors from '../../crypto-test-vectors.json'
import { bytesToHex, deriveLoginKeys, deriveRestKeys, hexToBytes, openFrame, sealFrame, utf8ToBytes } from '@/crypto'
import { loginRequest, restRequest } from './envelopes'
import { availableKey, deviceSnapshot, forgetDevice, loginKey } from './device'
import { login } from './login'
import { endSession, getSession, startSession } from './session'
import { fetchEmoteUsage, fetchLeaderboard, fetchLeaderboardCredits, fetchLeaderboardStats, fetchMyStats, postSealed } from './rest'

const fixture = vectors.login_envelope
const key = hexToBytes(fixture.k_user_hex)
const reply = JSON.parse(fixture.response.plaintext_utf8)
const token = hexToBytes(reply.session_token)
const sid = reply.session_id
const rest = deriveRestKeys(token)
const mockFetch = vi.fn()
const storage = new Map<string, string>()
const entered = { key: fixture.k_user_hex }

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(reply.issued_at * 1000)
  // 固定 nonce 和 IV，仅用来复现后端公开的互通向量。
  const bytes = [hexToBytes(reply.client_nonce), hexToBytes(fixture.request.iv_hex)]
  vi.stubGlobal('crypto', { getRandomValues(out: Uint8Array) { out.set(bytes.shift() ?? new Uint8Array(out.length)); return out } })
  storage.clear()
  vi.stubGlobal('window', { location: { origin: 'http://localhost' }, localStorage: {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => storage.set(key, value),
    removeItem: (key: string) => storage.delete(key),
  } })
  vi.stubGlobal('fetch', mockFetch)
})

afterEach(() => {
  endSession()
  mockFetch.mockReset()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

it('实际登录和 REST 传输与后端固定信封互通', async () => {
  mockFetch.mockResolvedValueOnce(Response.json({ frame: fixture.response.frame_hex }))
  const session = await login('tester', 'fixture', entered)
  expect(JSON.parse(mockFetch.mock.calls[0][1].body)).toEqual({ name: 'tester', frame: fixture.request.frame_hex })
  expect(session).toBe(getSession())
  expect(session.sessionId).toBe(sid)
  vi.stubGlobal('crypto', { getRandomValues(out: Uint8Array) { out.set(hexToBytes(vectors.rest_envelope.case.iv_hex)); return out } })
  mockFetch.mockResolvedValueOnce(Response.json({ frame: vectors.rest_envelope.response.frame_hex }))
  expect(await postSealed('/user/me', {})).toEqual({ points: 7 })
  expect(JSON.parse(mockFetch.mock.calls[1][1].body)).toEqual({ sid, frame: vectors.rest_envelope.case.frame_hex })
})

it.each([
  { name: 'other' }, { protocol: 'other' }, { role: 'client' }, { route: 'POST /user/me' },
  { client_nonce: 'different' }, { request_hash: 'mismatch' }, { ts: 1 }, { issued_at: 1 },
  { exp: reply.issued_at }, { session_token: 'not-a-token' }, { session_id: '' }, { rotate: 'false' },
  { max_skew_s: 0 }, { confirm_by: reply.issued_at },
  { absolute_exp: reply.exp - 1 }, { idle_seconds: 0 }, { activity_interval_seconds: reply.idle_seconds },
  { activity_interval_seconds: -1 }, { absolute_exp: null },
])('登录内容不匹配时不接纳会话 %#', async (change) => {
  const frame = sealFrame(deriveLoginKeys(key, 'server'), 1n, utf8ToBytes(JSON.stringify({ ...reply, ...change })), new Uint8Array(16))
  mockFetch.mockResolvedValueOnce(Response.json({ frame: bytesToHex(frame) }))
  await expect(login('tester', 'fixture', entered)).rejects.toMatchObject({ kind: 'bad_response' })
  expect(getSession()).toBeNull()
  expect(storage.size).toBe(0)
})

it('手动密钥只在登录成功后保存，登出保留，切换账号不能复用，忘记时不影响其他账号', async () => {
  const pending = Promise.withResolvers<Response>()
  mockFetch.mockReturnValueOnce(pending.promise)
  const result = login('tester', 'fixture', entered)
  expect(storage.size).toBe(0)
  pending.resolve(Response.json({ frame: fixture.response.frame_hex }))
  await result
  endSession()
  expect([...storage.keys()]).toEqual(['poker.k_user.v3:tester'])
  expect(storage.get('poker.k_user.v3:tester')).not.toContain(entered.key)
  expect((await loginKey('tester', 'fixture', { use: 'remembered' }, deviceSnapshot('tester')))?.key).toBe(entered.key)
  expect(availableKey('tester')).toBe('remembered')
  expect(availableKey('other')).toBeNull()
  await expect(login('other', 'fixture', { use: 'remembered' })).rejects.toMatchObject({ kind: 'no_key' })
  expect(mockFetch).toHaveBeenCalledTimes(1)
  storage.set('poker.k_user.v2:other', 'a'.repeat(32))
  expect(forgetDevice('tester', 'remembered')).toBe(true)
  expect(availableKey('tester')).toBeNull()
  expect(availableKey('other')).toBe('remembered')
})

it('旧版缓存需主动选择，成功后迁移至当前账号，原密钥无需重输', async () => {
  storage.set('poker.k_user', entered.key)
  expect(availableKey('tester')).toBe('legacy')
  await expect(login('tester', 'fixture', { use: 'remembered' })).rejects.toMatchObject({ kind: 'no_key' })
  expect(storage.get('poker.k_user')).toBe(entered.key)
  mockFetch.mockResolvedValueOnce(Response.json({ frame: fixture.response.frame_hex }))
  await login('tester', 'fixture', { use: 'legacy' })
  expect(storage.has('poker.k_user')).toBe(false)
  expect(availableKey('tester')).toBe('remembered')
  expect(availableKey('other')).toBeNull()
})

it('拒绝登录不会覆盖账号已有密钥或删除旧版记录', async () => {
  storage.set('poker.k_user', entered.key)
  storage.set('poker.k_user.v2:tester', 'b'.repeat(32))
  mockFetch.mockResolvedValue(new Response(null, { status: 401 }))
  await expect(login('tester', 'fixture', entered)).rejects.toMatchObject({ kind: 'rejected' })
  await expect(login('other', 'fixture', { use: 'legacy' })).rejects.toMatchObject({ kind: 'rejected' })
  expect((await loginKey('tester', 'fixture', { use: 'remembered' }, deviceSnapshot('tester')))?.key).toBe('b'.repeat(32))
  expect(storage.get('poker.k_user')).toBe(entered.key)
  expect(getSession()).toBeNull()
})

it('密钥格式有误时不发请求，禁用存储时仍能登录并得到提示', async () => {
  vi.stubGlobal('window', { get localStorage() { throw new Error('blocked') } })
  await expect(login('tester', 'fixture', { key: 'g'.repeat(32) })).rejects.toMatchObject({ kind: 'no_key' })
  expect(mockFetch).not.toHaveBeenCalled()
  expect(availableKey('tester')).toBeNull()
  mockFetch.mockResolvedValueOnce(Response.json({ frame: fixture.response.frame_hex }))
  const session = await login('tester', 'fixture', entered)
  expect(session).toBe(getSession())
  expect(session.deviceWarning).toContain('未能更新')
})

it.each([
  ['12', 12], ['0', 1], ['600', 30], ['invalid', 5], [null, 5],
] as const)('429 暂缓登录按 Retry-After 等待，响应头为 %s', async (header, seconds) => {
  const headers = header === null ? undefined : { 'Retry-After': header }
  mockFetch.mockResolvedValueOnce(new Response(null, { status: 429, headers }))
  await expect(login('tester', 'fixture', entered)).rejects.toMatchObject({ kind: 'throttled', retryAfter: seconds })
  expect(storage.size).toBe(0)
  expect(getSession()).toBeNull()
})

it('登录请求超时或使用不匹配的响应方向时拒绝', () => {
  const request = loginRequest('tester', 'fixture', key)
  expect(() => request.open(request.body)).toThrow()
  vi.advanceTimersByTime(60_000)
  expect(() => request.open({ frame: fixture.response.frame_hex })).toThrow()
})

function response(seq: bigint, change = {}) {
  const body = { protocol: 'rest-v1', role: 'server', route: 'POST /user/me', sid, data: { count: Number(seq) }, ...change }
  return Response.json({ frame: bytesToHex(sealFrame(rest, seq, utf8ToBytes(JSON.stringify(body)))) })
}

function beginSession() {
  startSession({ sessionId: sid, sessionToken: token, expiresAt: reply.exp, rotateHint: false })
}

it.each([
  { role: 'client' }, { protocol: 'old' }, { route: 'POST /hands' }, { sid: 'other' }, { data: [] },
])('响应方向、协议、路径、会话或类型不匹配时拒绝 %#', async (change) => {
  beginSession()
  mockFetch.mockResolvedValueOnce(response(1n, change))
  await expect(postSealed('/user/me', {})).rejects.toThrow()
})

it('一个请求只接受原会话的同序号响应', async () => {
  beginSession()
  mockFetch.mockResolvedValueOnce(response(2n))
  await expect(postSealed('/user/me', {})).rejects.toThrow(/sequence/)
  mockFetch.mockResolvedValueOnce(response(2n))
  const pending = postSealed('/user/me', {})
  beginSession()
  await expect(pending).rejects.toThrow(/session changed/)
})

it('并发请求按各自序号核对，允许后发先回', async () => {
  beginSession()
  const first = Promise.withResolvers<Response>()
  mockFetch.mockReturnValueOnce(first.promise).mockResolvedValueOnce(response(2n))
  const pending = postSealed('/user/me', {})
  expect(await postSealed('/user/me', {})).toEqual({ count: 2 })
  first.resolve(response(1n))
  expect(await pending).toEqual({ count: 1 })
})

it('WS 已续期时允许越过旧空闲时间接收 REST 响应，仍遵守绝对到期时间', async () => {
  startSession({
    sessionId: sid, sessionToken: token, expiresAt: reply.exp, rotateHint: false,
    policy: { absolute_exp: reply.absolute_exp, idle_seconds: reply.idle_seconds,
      activity_interval_seconds: reply.activity_interval_seconds },
  })
  vi.setSystemTime((reply.exp + 1) * 1000)
  mockFetch.mockResolvedValueOnce(response(1n))
  expect(await postSealed('/user/me', {})).toEqual({ count: 1 })
  vi.setSystemTime(reply.absolute_exp * 1000)
  mockFetch.mockResolvedValueOnce(response(2n))
  await expect(postSealed('/user/me', {})).rejects.toThrow('session changed')
})

it('REST 不能将本次请求当作响应', () => {
  const req = restRequest(rest, sid, 1n, '/user/me', {})
  expect(() => req.open(req.body)).toThrow()
})

function requestData(index: number) {
  const { frame } = JSON.parse(mockFetch.mock.calls[index][1].body)
  const { plaintext } = openFrame(rest, hexToBytes(frame))
  return JSON.parse(new TextDecoder().decode(plaintext)).data
}

it('个人统计轮询只发送时间范围，间隔 1.5 秒并在拿到结果后停止', async () => {
  beginSession()
  const route = 'POST /stats/me'
  const query = { user: 'other', since: 123 } // 旧调用方多传用户也不能改变查询对象
  const stats = { nickname: 'tester', summary: { hands: 42 } }
  mockFetch
    .mockResolvedValueOnce(response(1n, { route, data: { backfill_percent: 0 } }))
    .mockResolvedValueOnce(response(2n, { route, data: { backfill_percent: 80 } }))
    .mockResolvedValueOnce(response(3n, { route, data: stats }))
  const progress = vi.fn(() => true)
  const pending = fetchMyStats(query, progress)
  await vi.advanceTimersByTimeAsync(1499)
  expect(progress).toHaveBeenCalledWith(0)
  expect(mockFetch).toHaveBeenCalledTimes(1)
  await vi.advanceTimersByTimeAsync(1)
  expect(progress).toHaveBeenLastCalledWith(80)
  expect(mockFetch).toHaveBeenCalledTimes(2)
  await vi.advanceTimersByTimeAsync(1500)
  await expect(pending).resolves.toEqual(stats)
  await vi.advanceTimersByTimeAsync(3000)
  expect(mockFetch).toHaveBeenCalledTimes(3)
  for (const i of [0, 1, 2]) expect(requestData(i)).toEqual({ since: 123, report_progress: true })
})

it('余额榜使用全服总额，充值记录只传时间和游标，个人统计不指定用户', async () => {
  beginSession()
  const period = { period: 'month', month: '2026-06' } as const
  const entries = [{ rank: 1, nickname: 'other', points: 300, table_points: 50, total_points: 350, credit_count: 2, credit_amount: 150 }]
  const balances = { entries, total_points: 5100, ...period, current_month: '2026-07', metric: 'credit_amount', order: 'asc' }
  const credits = { entries: [], next_before: null, ...period, current_month: '2026-07' }
  const stats = { nickname: 'tester', summary: { hands: 42 } }
  mockFetch
    .mockResolvedValueOnce(response(1n, { route: 'POST /leaderboard', data: balances }))
    .mockResolvedValueOnce(response(2n, { route: 'POST /leaderboard/credits', data: credits }))
    .mockResolvedValueOnce(response(3n, { route: 'POST /stats/me', data: stats }))
  const query = { ...period, limit: 1, metric: 'credit_amount', order: 'asc' } as const
  await expect(fetchLeaderboard(query)).resolves.toEqual(balances)
  expect(requestData(0)).toEqual(query)
  await expect(fetchLeaderboardCredits({ ...query, before: 26 })).resolves.toEqual(credits)
  expect(requestData(1)).toEqual({ ...period, limit: 1, before: 26 })
  await expect(fetchMyStats()).resolves.toEqual(stats)
  expect(requestData(2)).toEqual({})
})

it('公开榜保留月份、指标和排序轮询，切回总榜后省略月份和其他用户字段', async () => {
  beginSession()
  const route = 'POST /leaderboard/stats'
  const query = { period: 'month', month: '2026-02', limit: 5, metric: 'emotes_per_hand', order: 'asc' } as const
  const data = { ...query, entries: [], current_month: '2026-03' }
  mockFetch
    .mockResolvedValueOnce(response(1n, { route, data: { backfill_percent: 18 } }))
    .mockResolvedValueOnce(response(2n, { route, data }))
    .mockResolvedValueOnce(response(3n, { route, data: { ...data, period: 'all', month: null } }))
  const request = fetchLeaderboardStats(query, () => true)
  await vi.advanceTimersByTimeAsync(1500)
  await expect(request).resolves.toEqual(data)
  for (const i of [0, 1]) expect(requestData(i)).toEqual({ ...query, report_progress: true })
  const all = { period: 'all', month: '2026-02', user: 'other' } as const
  await fetchLeaderboardStats(all)
  expect(requestData(2)).toEqual({ period: 'all' })
})

it('表情统计按总榜或指定月份、位置和玩家查询，回填期间保留条件', async () => {
  beginSession()
  const route = 'POST /leaderboard/stats'
  const global = { period: 'all', month: '2026-02', limit: 5, metric: 'net' } as const
  const personal = { period: 'month', month: '2026-02', position: 'BTN/SB', nickname: 'alice' } as const
  const entries = [{ emote: '67', count: 3 }]
  mockFetch
    .mockResolvedValueOnce(response(1n, { route, data: { entries: [] } }))
    .mockResolvedValueOnce(response(2n, { route, data: { backfill_percent: 25 } }))
    .mockResolvedValueOnce(response(3n, { route, data: { entries } }))
  await expect(fetchEmoteUsage(global)).resolves.toEqual({ entries: [] })
  expect(requestData(0)).toEqual({ period: 'all', emote_usage: true })
  const request = fetchEmoteUsage(personal, () => true)
  await vi.advanceTimersByTimeAsync(1500)
  await expect(request).resolves.toEqual({ entries })
  for (const i of [1, 2]) expect(requestData(i)).toEqual({ ...personal, emote_usage: true, report_progress: true })
})

it('完整牌桌榜和余额榜使用服务端条数上限，位置仅在选中时传入', async () => {
  beginSession()
  const stats = { period: 'all', position: 'BTN/SB', full: true, metric: 'three_bet_chances' } as const
  const balances = { period: 'month', full: true, metric: 'credit_count' } as const
  mockFetch
    .mockResolvedValueOnce(response(1n, { route: 'POST /leaderboard/stats', data: { entries: [], truncated: true } }))
    .mockResolvedValueOnce(response(2n, { route: 'POST /leaderboard', data: { entries: [], truncated: false } }))
  await expect(fetchLeaderboardStats(stats)).resolves.toMatchObject({ truncated: true })
  expect(requestData(0)).toEqual(stats)
  await expect(fetchLeaderboard(balances)).resolves.toMatchObject({ truncated: false })
  expect(requestData(1)).toEqual(balances)
})

it.each(['换号', '注销'])('个人统计响应返回前%s，丢弃旧会话的结果', async reason => {
  beginSession()
  const pending = Promise.withResolvers<Response>()
  mockFetch.mockReturnValueOnce(pending.promise)
  const request = fetchMyStats()
  if (reason === '换号') beginSession()
  else endSession()
  pending.resolve(response(1n, { route: 'POST /stats/me', data: { nickname: 'tester' } }))
  await expect(request).rejects.toThrow('session changed')
})

it.each(['切换会话', '注销', '离开页面'])('统计轮询间隔中%s时不再发请求', async reason => {
  beginSession()
  mockFetch.mockResolvedValueOnce(response(1n, { route: 'POST /stats/me', data: { backfill_percent: 40 } }))
  let alive = true
  const progress = vi.fn(() => alive)
  const pending = fetchMyStats({}, progress)
  await vi.advanceTimersByTimeAsync(500)
  expect(progress).toHaveBeenCalledWith(40)
  if (reason === '切换会话') beginSession()
  else if (reason === '注销') endSession()
  else alive = false
  const cancelled = expect(pending).rejects.toThrow('statistics view changed')
  await vi.advanceTimersByTimeAsync(3000)
  await cancelled
  expect(mockFetch).toHaveBeenCalledTimes(1)
})

it('统计进度返回时页面已关闭，立即停止轮询', async () => {
  beginSession()
  mockFetch.mockResolvedValueOnce(response(1n, { route: 'POST /stats/me', data: { backfill_percent: 20 } }))
  await expect(fetchMyStats({}, () => false)).rejects.toThrow('statistics view changed')
  expect(vi.getTimerCount()).toBe(0)
  expect(mockFetch).toHaveBeenCalledTimes(1)
})
