import { useState } from "react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { grantChips, resolveWithdrawal, type GrantRecipient, type Withdrawal } from "@/transport/wallet"
import { chipAmount, grantCapacity, validReference } from "@/utils/chips"
import type { Submit } from "./useWallet"

type Controls = { disabled: boolean; submit: Submit }

export function DirectGrant({ players, limit, disabled, submit }: Controls & { players: GrantRecipient[]; limit: number }) {
  const [recipient, setRecipient] = useState("")
  const [value, setValue] = useState("")
  const [reason, setReason] = useState("")
  const [confirmed, setConfirmed] = useState(false)
  const player = players.find((item) => String(item.uid) === recipient)
  const maximum = player ? grantCapacity(player, limit) : 0
  const amount = chipAmount(value, maximum)
  const valid = player && amount && validReference(reason)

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
        return `发放单 #${receipt.id} · ${player.nickname}（UID ${player.uid}）+${amount.toLocaleString()}，${receipt.status === "approved" ? "已发放" : "正在发放，请勿重复操作"}。`
      })
    }}>
      <h2 className="text-lg font-semibold text-emerald-200">直接发放筹码</h2>
      <p className="text-sm text-muted-foreground">只能发到其他已离房玩家的账户。待批、发放中或提现中的玩家暂不可选。自己加码请提交申请后审批。</p>
      <select aria-label="发放对象" value={recipient} disabled={disabled}
        onChange={(event) => { setRecipient(event.target.value); setConfirmed(false) }}
        className="h-10 w-full rounded-md border border-input bg-background px-2 text-sm">
        <option value="">选择玩家</option>
        {players.map((p) => <option key={p.uid} value={p.uid}>{p.nickname} · UID {p.uid}</option>)}
      </select>
      {player && <p className="text-sm text-emerald-200">账户余额 {player.points.toLocaleString()}，本次最多发放 {maximum.toLocaleString()}</p>}
      <Input aria-label="发放数额" inputMode="numeric" placeholder="发放数额" value={value} disabled={disabled}
        onChange={(event) => { setValue(event.target.value); setConfirmed(false) }} />
      <Input aria-label="发放原因" placeholder="发放原因（1–100 个字符）" value={reason} disabled={disabled}
        onChange={(event) => { setReason(event.target.value); setConfirmed(false) }} />
      {value && player && !amount && <p className="text-sm text-amber-200">请填写额度内的正整数。</p>}
      {reason && !validReference(reason) && <p className="text-sm text-amber-200">请填写 1–100 个字符的发放原因。</p>}
      <label className="flex items-center gap-2 break-words text-sm">
        <input type="checkbox" checked={confirmed} disabled={!valid || disabled} onChange={(event) => setConfirmed(event.target.checked)} />
        {player && amount ? `确认给 ${player.nickname}（UID ${player.uid}）发放 ${amount.toLocaleString()} 积分` : "确认发放对象与金额"}
      </label>
      <Button disabled={!valid || !confirmed || disabled}>确认发放</Button>
    </form>
  )
}

function Review({ row, disabled, submit }: Controls & { row: Withdrawal }) {
  const [choice, setChoice] = useState<"paid" | "reject" | null>(null)
  const [value, setValue] = useState("")
  const paid = choice === "paid"
  return (
    <li className="space-y-2 border-t border-white/10 pt-3" data-withdrawal={row.uid}>
      <div className="flex flex-wrap justify-between gap-1 font-semibold">
        <span className="break-all">{row.nickname} · UID {row.uid}</span>
        <span className="num">{row.amount.toLocaleString()} 积分</span>
      </div>
      <p className="text-xs text-muted-foreground">#{row.id} · {new Date(row.created_at).toLocaleString()}</p>
      {row.status === "paid" ? <p className="text-sm text-amber-200">已付款，等待玩家确认到账</p> : (
        <div className="space-y-2">
          <div className="flex gap-2">
            <Button variant={paid ? "default" : "outline"} size="sm" disabled={disabled}
              onClick={() => { setChoice("paid"); setValue("") }}>已线下付款</Button>
            <Button variant={choice === "reject" ? "destructive" : "outline"} size="sm" disabled={disabled}
              onClick={() => { setChoice("reject"); setValue("") }}>拒绝提现</Button>
          </div>
          {choice && (
            <>
              <p className="text-sm text-muted-foreground">
                {paid ? "仅在完成线下付款后确认。提交将立即扣除该玩家账户余额。" : "拒绝后不扣款，原因将发给申请人。"}
              </p>
              <Input aria-label={paid ? "线下凭证编号" : "拒绝原因"} value={value} disabled={disabled}
                placeholder={paid ? "线下凭证编号（1–100 个字符）" : "拒绝原因（1–100 个字符）"}
                onChange={(event) => setValue(event.target.value)} />
              <Button disabled={disabled || !validReference(value)} onClick={() => void submit(async () => {
                await resolveWithdrawal(row.id, paid, value)
                return `提现单 #${row.id} ${paid ? "已标记付款，等待玩家确认到账。" : "已拒绝，未扣款。"}`
              })}>{paid ? "确认已付款并扣款" : "确认拒绝"}</Button>
            </>
          )}
        </div>
      )}
    </li>
  )
}

export function WithdrawalQueue({ rows, ...controls }: Controls & { rows: Withdrawal[] }) {
  return (
    <section className="space-y-3 rounded-2xl border border-emerald-400/30 bg-card/95 p-5">
      <h2 className="text-lg font-semibold text-emerald-200">提现管理 · {rows.length}</h2>
      {rows.length === 0 && <p className="text-sm text-muted-foreground">暂无未完成的提现。</p>}
      <ul className="space-y-4">{rows.map((row) => <Review key={row.id} row={row} {...controls} />)}</ul>
    </section>
  )
}
