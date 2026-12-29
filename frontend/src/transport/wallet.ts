import { postSealed, RestError } from './rest'
import { requireSession, type Session } from './session'

export interface Withdrawal {
  id: number
  uid: number
  nickname: string
  amount: number
  status: 'pending' | 'paid'
  created_at: string
  paid_at: string | null
}

export interface WalletEntry {
  id: number
  kind: string
  /** 账户与桌上筹码合计的增减，买入通常为 0。 */
  amount: number
  points: number
  table_points: number
  created_at: string
  reference: string
}

export interface Wallet {
  points: number
  table_points: number
  holding_limit: number
  withdrawal: Withdrawal | null
  last_rejection: { amount: number; reason: string; resolved_at: string } | null
  entries: WalletEntry[]
}

export interface GrantRecipient {
  uid: number
  nickname: string
  points: number
  in_room: boolean
  grant_capacity: number
}

export function fetchWallet(before?: number): Promise<Wallet> {
  return postSealed('/chips/wallet', before === undefined ? {} : { before })
}

export async function fetchRecipients(): Promise<GrantRecipient[]> {
  return (await postSealed<{ players: GrantRecipient[] }>('/admin/players', {})).players
}

export async function fetchWithdrawals(): Promise<Withdrawal[]> {
  return (await postSealed<{ withdrawals: Withdrawal[] }>('/admin/withdrawals', {})).withdrawals
}

type Receipt = { id: number; status: string }
type Submission = { clientId: string; pending?: Promise<Receipt> }
// 超时或掉线后保留该操作的业务 ID，切页再试仍可复用。每次重试的 REST 信封独立生成。
const submissions = new WeakMap<Session, Map<string, Submission>>()

function submit(path: string, payload: { amount: number; uid?: number; reason?: string }): Promise<Receipt> {
  const session = requireSession()
  const operations = submissions.get(session) ?? new Map<string, Submission>()
  submissions.set(session, operations)
  const key = JSON.stringify([path, payload])
  let op = operations.get(key)
  if (!op) {
    const bytes = crypto.getRandomValues(new Uint8Array(16))
    op = { clientId: Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('') }
    operations.set(key, op)
  }
  if (op.pending) return op.pending
  op.pending = postSealed<Receipt>(path, { ...payload, client_id: op.clientId }).then(
    (receipt) => {
      operations.delete(key)
      return receipt
    },
    (err) => {
      if (err instanceof RestError && [400, 401, 403, 404, 409, 422].includes(err.status)) operations.delete(key)
      else op.pending = undefined
      throw err
    },
  )
  return op.pending
}

export function grantChips(uid: number, amount: number, reason: string) {
  return submit('/admin/grant', { uid, amount, reason: reason.trim() })
}

export function requestWithdrawal(amount: number) {
  return submit('/chips/withdraw', { amount })
}

export function resolveWithdrawal(id: number, paid: boolean, reference: string): Promise<{ status: string }> {
  return postSealed('/admin/withdrawal', { id, paid, reference: reference.trim() })
}

export function confirmWithdrawal(id: number): Promise<{ status: string }> {
  return postSealed('/chips/confirm', { id })
}
