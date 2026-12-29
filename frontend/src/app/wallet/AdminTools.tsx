import { useState } from "react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { resolveWithdrawal, type Withdrawal } from "@/transport/wallet"
import { validReference } from "@/utils/chips"
import type { Submit } from "./useWallet"

type Controls = { disabled: boolean; submit: Submit }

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
