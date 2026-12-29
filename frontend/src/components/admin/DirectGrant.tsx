import { useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { grantChips, type GrantRecipient } from "@/transport/wallet"
import { chipAmount, grantCapacity, validReference } from "@/utils/chips"

type Controls = { disabled: boolean; submit: (task: () => Promise<string>) => Promise<boolean> }

export default function DirectGrant({ players, limit, disabled, submit }: Controls & { players: GrantRecipient[]; limit: number }) {
  const [recipient, setRecipient] = useState("")
  const [value, setValue] = useState("")
  const [reason, setReason] = useState("")
  const [confirmed, setConfirmed] = useState(false)
  const player = players.find((item) => String(item.uid) === recipient)
  const maximum = player ? grantCapacity(player, limit) : 0
  const amount = chipAmount(value, maximum)
  const valid = player && amount && validReference(reason)
  useEffect(() => {
    if (!valid) setConfirmed(false)
  }, [valid])

  return (
    <form className="space-y-3 rounded-2xl border border-emerald-400/30 bg-card/95 p-5" onSubmit={(event) => {
      event.preventDefault()
      if (disabled || !confirmed || !player || !amount || !validReference(reason)) return
      void submit(async () => {
        const receipt = await grantChips(player.uid, amount, reason)
        setRecipient("")
        setValue("")
        setReason("")
        setConfirmed(false)
        return `发放单 #${receipt.id} · ${player.nickname}（UID ${player.uid}）+${amount.toLocaleString()}，${receipt.status === "approved" ? "已发放" : "已提交，请在筹码账本核对到账"}。`
      })
    }}>
      <h2 className="text-lg font-semibold text-emerald-200">直接发放积分</h2>
      <p className="text-sm text-muted-foreground">积分只发放到其他玩家的账户。待批、发放中或账户冻结的玩家暂不可选。</p>
      <select aria-label="发放对象" value={recipient} disabled={disabled}
        onChange={(event) => { setRecipient(event.target.value); setConfirmed(false) }}
        className="h-10 w-full min-w-0 rounded-md border border-input bg-background px-2 text-sm">
        <option value="">选择玩家</option>
        {players.map((p) => <option key={p.uid} value={p.uid}>{p.nickname} · UID {p.uid}{p.in_room && " · 在房"}</option>)}
      </select>
      {player && <p className="text-sm text-emerald-200">账户余额 {player.points.toLocaleString()}，本次最多发放 {maximum.toLocaleString()}</p>}
      <Input aria-label="发放数额" inputMode="numeric" placeholder="发放数额" value={value} disabled={disabled}
        onChange={(event) => { setValue(event.target.value); setConfirmed(false) }} />
      <Input aria-label="发放原因" placeholder="发放原因（1–100 个字符）" value={reason} disabled={disabled}
        onChange={(event) => { setReason(event.target.value); setConfirmed(false) }} />
      {value && player && !amount && <p className="text-sm text-amber-200">请填写额度内的正整数。</p>}
      {reason && !validReference(reason) && <p className="text-sm text-amber-200">请填写 1–100 个字符的发放原因。</p>}
      <label className="flex items-center gap-2 break-all text-sm">
        <input type="checkbox" checked={confirmed} disabled={!valid || disabled} onChange={(event) => setConfirmed(event.target.checked)} />
        {player && amount ? `确认给 ${player.nickname}（UID ${player.uid}）发放 ${amount.toLocaleString()} 积分` : "确认收款玩家与金额"}
      </label>
      <Button disabled={!valid || !confirmed || disabled}>确认发放</Button>
    </form>
  )
}
