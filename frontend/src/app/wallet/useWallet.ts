import { useCallback, useEffect, useRef, useState } from "react"
import { useRouter } from "next/navigation"
import { loadChipRequests } from "@/store/actions"
import { setMe } from "@/store/room"
import { getSession } from "@/transport/session"
import { fetchProfile, RestError, type Profile } from "@/transport/rest"
import {
  fetchRecipients, fetchWallet, fetchWithdrawals,
  type GrantRecipient, type Wallet, type Withdrawal,
} from "@/transport/wallet"

export type Submit = (task: () => Promise<string>) => Promise<boolean>

function message(err: unknown): string {
  if (err instanceof RestError) {
    if (err.status === 401) return "会话已过期，请重新登录。"
    if (err.status === 403) return "当前账号无法执行此操作。"
    if (err.status === 400 || err.status === 422) return "请检查金额、持有上限和填写内容。"
    if (err.status === 409) return "状态已变化，请确认收款人已离房，并核对账户上限和待处理申请。"
  }
  return "暂时无法确认操作结果。请核对流水，重试时保持填写内容不变。"
}

export function useWallet() {
  const router = useRouter()
  const [profile, setProfile] = useState<Profile | null>(null)
  const [wallet, setWallet] = useState<Wallet | null>(null)
  const [recipients, setRecipients] = useState<GrantRecipient[]>([])
  const [withdrawals, setWithdrawals] = useState<Withdrawal[]>([])
  const [error, setError] = useState("")
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(false)
  const active = useRef(false)
  const latest = useRef<symbol | null>(null)

  const refresh = useCallback(async () => {
    const session = getSession()
    if (!session) return router.replace("/")
    const request = Symbol()
    latest.current = request
    const current = () => request === latest.current && getSession() === session
    setLoading(true)
    try {
      const [user, data] = await Promise.all([fetchProfile(), fetchWallet()])
      if (!current()) return
      setMe(user.nickname, user.is_admin ?? false, user.operation_mode ?? "live")
      setProfile(user)
      setWallet(data)
      const [players, pending] = await Promise.all([
        user.is_admin && user.operation_mode !== "trial" ? fetchRecipients() : [],
        user.is_admin ? fetchWithdrawals() : [],
        loadChipRequests(user.is_admin ?? false),
      ])
      if (!current()) return
      setRecipients(players)
      setWithdrawals(pending)
      setError("")
    } catch (err) {
      if (!current()) return
      if (err instanceof RestError && err.status === 401) router.replace("/?reason=expired")
      else setError("钱包数据未能完整更新，请刷新后再操作。")
    } finally {
      if (current()) setLoading(false)
    }
  }, [router])

  useEffect(() => {
    void refresh()
    const poll = setInterval(() => {
      if (!document.hidden && !active.current) void refresh()
    }, 15_000)
    return () => {
      latest.current = null
      clearInterval(poll)
    }
  }, [refresh])

  const submit: Submit = async (task) => {
    if (active.current) return false
    active.current = true
    setBusy(true)
    setNotice(null)
    try {
      const text = await task()
      setNotice({ ok: true, text })
      return true
    } catch (err) {
      setNotice({ ok: false, text: message(err) })
      return false
    } finally {
      await refresh()
      active.current = false
      setBusy(false)
    }
  }
  return { profile, wallet, recipients, withdrawals, error, notice, loading, busy, refresh, submit }
}
