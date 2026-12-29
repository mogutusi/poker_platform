import { useState } from "react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { confirmWithdrawal, requestWithdrawal, type Wallet } from "@/transport/wallet"
import { chipAmount } from "@/utils/chips"
import type { Submit } from "./useWallet"

interface Props {
  wallet: Wallet
  live: boolean
  hasRequest: boolean
  inRoom: boolean
  disabled: boolean
  submit: Submit
}

export default function WithdrawalForm({ wallet, live, hasRequest, inRoom, disabled, submit }: Props) {
  const paused = live ? "入桌和加码" : "入桌"
  const [value, setValue] = useState("")
  const [checked, setChecked] = useState(false)
  const amount = chipAmount(value, wallet.points)
  const { withdrawal, last_rejection } = wallet
  if (withdrawal) {
    const paid = withdrawal.status === "paid"
    return (
      <section className="space-y-3 rounded-2xl border border-amber-400/40 bg-amber-400/10 p-5" data-testid="active-withdrawal">
        <p className="text-xs text-amber-200">提现单 #{withdrawal.id} · {new Date(withdrawal.created_at).toLocaleString()}</p>
        <h2 className="text-lg font-semibold">{withdrawal.amount.toLocaleString()} 积分 · {paid ? "待确认到账" : "等待管理员付款"}</h2>
        <p className="text-sm leading-6">
          {paid ? "管理员已标记付款，账户已扣款。请核实实际到账，未到账请联系管理员。" : "申请已提交，管理员标记付款时才会扣款。"}
          提现期间暂停{paused}，申请被拒或确认到账后恢复。
        </p>
        {paid && (
          <div className="flex flex-wrap items-center gap-3">
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={checked} onChange={(event) => setChecked(event.target.checked)} />
              我已实际收到这笔款项
            </label>
            <Button disabled={disabled || !checked} onClick={() => void submit(async () => {
              await confirmWithdrawal(withdrawal.id)
              return `已确认到账，${paused}已恢复。`
            })}>确认到账</Button>
          </div>
        )}
      </section>
    )
  }
  const blocked = hasRequest || inRoom || wallet.table_points > 0
  return (
    <section className="space-y-3 rounded-2xl border border-primary/25 bg-card/95 p-5">
      <h2 className="text-lg font-semibold">申请提现</h2>
      {last_rejection && (
        <p className="break-words text-sm text-amber-200">
          上次提现 {last_rejection.amount.toLocaleString()} 积分被拒，未扣款。{last_rejection.reason}
        </p>
      )}
      <p className="text-sm leading-6 text-muted-foreground">
        只能提现账户余额。提交后立即暂停{paused}，直至申请被拒或你确认到账。管理员标记付款时扣款。
      </p>
      {blocked ? (
        <p className="text-sm text-amber-200">{hasRequest ? "请先撤回或等待处理加码申请。" : "请先离开牌桌再提现。"}</p>
      ) : (
        <form className="space-y-3" onSubmit={(event) => {
          event.preventDefault()
          if (disabled || !amount || !checked) return
          void submit(async () => {
            const result = await requestWithdrawal(amount)
            return `提现单 #${result.id} 已提交，${paused}已暂停。`
          })
        }}>
          <Input aria-label="提现金额" inputMode="numeric" value={value} disabled={disabled}
            placeholder={`最多 ${wallet.points.toLocaleString()} 积分`}
            onChange={(event) => { setValue(event.target.value); setChecked(false) }} />
          {value && !amount && <p className="text-sm text-amber-200">请填写不超过账户余额的正整数。</p>}
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={checked} disabled={!amount || disabled} onChange={(event) => setChecked(event.target.checked)} />
            我确认提现{amount ? ` ${amount.toLocaleString()} 积分` : ""}并同意暂停{paused}
          </label>
          <Button disabled={disabled || !amount || !checked}>提交提现申请</Button>
        </form>
      )}
    </section>
  )
}
