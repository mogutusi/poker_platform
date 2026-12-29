"use client"

import { useEffect } from "react"
import { RefreshCw } from "lucide-react"
import AppNav from "@/components/AppNav"
import RequestChips from "@/components/RequestChips"
import ChipRequests from "@/components/admin/ChipRequests"
import ChipLedger from "@/components/admin/ChipLedger"
import { Button } from "@/components/ui/button"
import { useRoom } from "@/store/useRoom"
import { grantCapacity } from "@/utils/chips"
import { useWallet } from "./useWallet"
import { DirectGrant, WithdrawalQueue } from "./AdminTools"
import Entries from "./Entries"
import WithdrawalForm from "./WithdrawalForm"

export default function WalletPage() {
  const { profile, wallet, recipients, withdrawals, error, notice, loading, busy, refresh, submit } = useWallet()
  const state = useRoom()
  const live = state.operationMode === "live" && profile?.operation_mode !== "trial"
  const mine = state.grantIssuing || state.chipRequests.some((request) => request.nickname === profile?.nickname)
  const controls = { disabled: busy || !!error, submit }
  useEffect(() => {
    if (state.myRequestResult) void refresh()
  }, [state.myRequestResult, refresh])

  return (
    <main className="min-h-screen bg-background p-4 text-foreground md:p-8">
      <div className="mx-auto flex max-w-5xl flex-col gap-5">
        <AppNav />
        <header className="flex items-center justify-between gap-3">
          <h1 className="text-2xl font-semibold text-primary">筹码钱包</h1>
          <Button variant="outline" size="sm" disabled={busy || loading} onClick={() => void refresh()}>
            <RefreshCw className={loading ? "animate-spin" : ""} aria-hidden />刷新钱包
          </Button>
        </header>
        {error && <p role="alert" className="rounded-xl bg-rose-400/10 p-3 text-sm text-rose-200">{error}</p>}
        {notice && (
          <p role="status" className={`sticky top-3 z-20 break-words rounded-xl border bg-card p-3 text-sm shadow-xl ${notice.ok ? "border-emerald-400/40 text-emerald-200" : "border-rose-400/40 text-rose-200"}`}>
            {notice.text}
          </p>
        )}
        {!wallet && !error && <p className="text-sm text-muted-foreground">正在读取钱包…</p>}
        {wallet && profile && (
          <>
            <section className="space-y-4 rounded-2xl border border-primary/30 bg-gradient-to-br from-primary/10 to-card p-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="break-all text-lg font-semibold">{profile.nickname}</p>
                <div className="flex flex-wrap items-center gap-2">
                  {live && !wallet.withdrawal && !error && (
                    <RequestChips state={state} capacity={grantCapacity(wallet, wallet.holding_limit)} />
                  )}
                  {live && profile.is_admin && <ChipLedger state={state} />}
                </div>
              </div>
              <dl className="grid gap-4 sm:grid-cols-3">
                <Balance label="账户余额" value={wallet.points} />
                <Balance label="桌上筹码" value={wallet.table_points} />
                <Balance label="合计持有" value={wallet.points + wallet.table_points} />
              </dl>
              <p className="text-xs leading-5 text-muted-foreground">
                {live ? `离房后才可申请，发放后账户余额上限为 ${wallet.holding_limit.toLocaleString()}。牌局赢得的筹码可超过上限。` : "试运营期间仅发放初始积分。"}
              </p>
            </section>
            <div className="grid items-start gap-5 lg:grid-cols-2">
              <div className="flex min-w-0 flex-col gap-5">
                <WithdrawalForm key={wallet.withdrawal?.id ?? "new"} wallet={wallet} hasRequest={mine} live={live} inRoom={state.grantInRoom} {...controls} />
                {profile.is_admin && (
                  <>
                    {live && <ChipRequests state={state} floating={false} />}
                    {live && <DirectGrant players={recipients} limit={wallet.holding_limit} {...controls} />}
                    <WithdrawalQueue rows={withdrawals} {...controls} />
                  </>
                )}
              </div>
              <Entries key={wallet.entries[0]?.id ?? "empty"} entries={wallet.entries} />
            </div>
          </>
        )}
      </div>
    </main>
  )
}

function Balance({ label, value }: { label: string; value: number }) {
  return (
    <div className="flex items-center justify-between gap-2 sm:block">
      <dt className="text-sm text-muted-foreground">{label}</dt>
      <dd className="num font-condensed text-2xl font-semibold text-primary sm:text-3xl">{value.toLocaleString()}</dd>
    </div>
  )
}
