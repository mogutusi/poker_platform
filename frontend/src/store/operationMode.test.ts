import { afterEach, expect, it, vi } from 'vitest'
import { fetchMyChipRequest, fetchPendingChipRequests } from '@/transport/rest'
import { loadChipRequests } from './actions'
import { applyServerMessage, getRoomState, resetRoom, setChipRequests, setMe } from './room'

vi.mock('@/transport/rest', () => ({ fetchMyChipRequest: vi.fn(), fetchPendingChipRequests: vi.fn() }))
const mine = { pending: null, in_room: false, issuing: false, withdrawal: null, grant_capacity: 5000, points: 70000, holding_limit: 100000 }
afterEach(() => { resetRoom(); vi.clearAllMocks() })

it('试运营管理员可在牌桌审批，改昵称不会重置运营模式', async () => {
  expect(getRoomState().operationMode).toBeNull()
  setMe('alice', true, 'trial')
  setChipRequests([{ id: 2, amount: 1, nickname: 'bob' }])
  vi.mocked(fetchMyChipRequest).mockResolvedValue({ ...mine, operation_mode: 'trial', in_room: true })
  const pending = [{ id: 3, amount: 5000, nickname: 'frank' }]
  vi.mocked(fetchPendingChipRequests).mockResolvedValue(pending)
  await loadChipRequests(true)
  setMe('alice2')
  expect(getRoomState()).toMatchObject({ operationMode: 'trial', grantInRoom: true, chipRequests: pending, isAdmin: true })
  expect(fetchPendingChipRequests).toHaveBeenCalledOnce()
  const closed = { type: 'chip_request_closed', id: 3, amount: 5000, nickname: 'frank', outcome: 'approved' } as const
  applyServerMessage(closed)
  expect(getRoomState()).toMatchObject({ lastManagedGrant: closed, myRequestResult: null, grantFunds: { grant_capacity: 5000 } })
})

it('局内申请到账使本人余额失效，慢查询不能覆盖推送', async () => {
  setMe('bob', false, 'trial')
  vi.mocked(fetchMyChipRequest).mockResolvedValue({ ...mine, in_room: true, pending: { id: 1, amount: 5000 } })
  await loadChipRequests(false)
  expect(getRoomState()).toMatchObject({ grantFunds: { grant_capacity: 5000 }, chipRequests: [{ id: 1, nickname: 'bob' }] })
  expect(fetchPendingChipRequests).not.toHaveBeenCalled()
  const stale = loadChipRequests(false)
  applyServerMessage({ type: 'chip_request_closed', id: 1, amount: 5000, nickname: 'bob', outcome: 'approved' })
  await stale
  expect(getRoomState()).toMatchObject({ chipRequests: [], grantFunds: null, myRequestResult: { amount: 5000, outcome: 'approved' } })
})

it('较早的查询先返回也不能阻止最新的余额更新', async () => {
  setMe('bob', false, 'trial')
  vi.mocked(fetchMyChipRequest).mockResolvedValueOnce(mine).mockResolvedValueOnce({ ...mine, points: 75000, grant_capacity: 0 })
  await Promise.all([loadChipRequests(false), loadChipRequests(false)])
  expect(getRoomState().grantFunds).toMatchObject({ points: 75000, grant_capacity: 0 })
})

it('正常运营时仅管理员读取待批申请，旧接口兼容原模式', async () => {
  setMe('alice', true)
  vi.mocked(fetchMyChipRequest).mockResolvedValue(mine)
  vi.mocked(fetchPendingChipRequests).mockResolvedValue([])
  await loadChipRequests(true)
  expect(getRoomState().operationMode).toBe('live')
  await loadChipRequests(false)
  expect(fetchPendingChipRequests).toHaveBeenCalledOnce()
})
