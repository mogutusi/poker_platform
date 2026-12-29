import { afterEach, expect, it, vi } from 'vitest'
import { fetchMyChipRequest, fetchPendingChipRequests } from '@/transport/rest'
import { loadChipRequests } from './actions'
import { getRoomState, resetRoom, setChipRequests, setMe } from './room'

vi.mock('@/transport/rest', () => ({ fetchMyChipRequest: vi.fn(), fetchPendingChipRequests: vi.fn() }))
const mine = { pending: null, in_room: false, issuing: false, withdrawal: null, grant_capacity: 0 }
afterEach(() => { resetRoom(); vi.clearAllMocks() })

it('试运营不访问管理员审批接口、不展示旧申请，改昵称不会重置运营模式', async () => {
  expect(getRoomState().operationMode).toBeNull()
  setMe('alice', true, 'trial')
  setChipRequests([{ id: 2, amount: 1, nickname: 'bob' }])
  vi.mocked(fetchMyChipRequest).mockResolvedValue({ ...mine, operation_mode: 'trial', in_room: true })
  await loadChipRequests(true)
  setMe('alice2')
  expect(getRoomState()).toMatchObject({ operationMode: 'trial', grantInRoom: true, chipRequests: [], isAdmin: true })
  expect(fetchPendingChipRequests).not.toHaveBeenCalled()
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
