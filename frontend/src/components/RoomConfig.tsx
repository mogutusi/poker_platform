'use client'

import { useState } from 'react'
import { setAutoNext, setBuyIn, setBuyInLimits, setSevenDeuce, setSmallBlind, setTablePaused, transferHost } from '@/store/actions'
import { useRoom } from '@/store/useRoom'

const amountClass = 'h-10 w-full min-w-0 rounded border border-primary/40 bg-black/30 px-2 text-[16px] tabular-nums text-ink placeholder:text-muted-ink'
const saveClass = 'h-10 shrink-0 rounded bg-primary px-3 font-semibold text-primary-foreground hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-40'

function AmountSetting({ blind = false, current, disabled }: {
  blind?: boolean
  current: number
  disabled: boolean
}) {
  const [draft, setDraft] = useState('')
  const id = blind ? 'cfg-sb' : 'cfg-bi'
  const amount = Number(draft)
  const canSave = !disabled && Number.isSafeInteger(amount) && amount > 0 && amount !== current
  return (
    <form onSubmit={(e) => {
      e.preventDefault()
      if (canSave) (blind ? setSmallBlind : setBuyIn)(amount)
    }}>
      <label className="font-semibold text-ink" htmlFor={id}>
        {blind ? '小盲（大盲自动 ×2）' : '默认买入额'}
      </label>
      {!blind && <p className="mt-1 text-muted-ink">只预填玩家的买入框，不改变买入下限或上限。</p>}
      <div className="mt-1.5 flex gap-2">
        <input
          id={id}
          type="number"
          inputMode="numeric"
          min={1}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          placeholder={String(current)}
          className={amountClass}
        />
        <button type="submit" disabled={!canSave} className={saveClass}>
          {blind ? '改小盲' : '保存默认额'}
        </button>
      </div>
      {blind && canSave && <p className="mt-1 text-muted-ink">大盲将变成 {amount * 2}</p>}
    </form>
  )
}

function BuyInLimits({ min, max, defaultAmount, disabled }: {
  min: number
  max: number
  defaultAmount: number
  disabled: boolean
}) {
  const [low, setLow] = useState('')
  const [high, setHigh] = useState('')
  const nextMin = low === '' ? min : Number(low)
  const nextMax = high === '' ? max : Number(high)
  const valid = Number.isSafeInteger(nextMin) && Number.isSafeInteger(nextMax) && nextMin > 0 && nextMin <= nextMax
  const changed = nextMin !== min || nextMax !== max
  const nextDefault = Math.max(nextMin, Math.min(nextMax, defaultAmount))
  const canSave = !disabled && valid && changed

  return (
    <form className="rounded-lg border border-primary/35 bg-primary/5 p-3" onSubmit={(e) => {
      e.preventDefault()
      if (canSave) setBuyInLimits(nextMin, nextMax)
    }}>
      <div className="grid grid-cols-2 gap-2">
        <label className="font-semibold text-ink" htmlFor="cfg-bmin">
          买入下限
          <input id="cfg-bmin" type="number" inputMode="numeric" min={1}
            value={low} onChange={(e) => setLow(e.target.value)} placeholder={String(min)}
            className={`${amountClass} mt-1.5`} />
        </label>
        <label className="font-semibold text-ink" htmlFor="cfg-bmax">
          买入上限
          <input id="cfg-bmax" type="number" inputMode="numeric" min={1}
            value={high} onChange={(e) => setHigh(e.target.value)} placeholder={String(max)}
            className={`${amountClass} mt-1.5`} />
        </label>
      </div>
      <p className="mt-2 leading-relaxed text-muted-ink">留空沿用当前值。范围适用于首次买入和输光后重新买入。</p>
      {!valid && <p className="mt-1 text-[#ff9aa2]" role="alert">请输入正整数，下限不能高于上限。</p>}
      {valid && changed && (
        <p className="mt-1 text-amber-200">
          待保存 {nextMin.toLocaleString()}–{nextMax.toLocaleString()}
          {nextDefault !== defaultAmount && `，默认买入将调整为 ${nextDefault.toLocaleString()}`}
        </p>
      )}
      <button type="submit" data-testid="cfg-limits-save" disabled={!canSave} className={`${saveClass} mt-2 w-full`}>
        保存买入范围
      </button>
    </form>
  )
}

export default function RoomConfig() {
  const state = useRoom()
  const [open, setOpen] = useState(false)
  const [successor, setSuccessor] = useState('')

  const inHand = state.handStatus !== null
  if (!state.room || !state.host) return null
  const isHost = state.me === state.host
  const candidates = [
    ...state.seats.filter((s) => s.status !== 'offline').map((s) => s.nickname),
    ...state.watchers,
  ].filter((n) => n !== state.me)
  const selected = candidates.includes(successor) ? successor : ''

  const disconnected = state.connection !== 'open'
  const pauseLabel = state.paused
    ? inHand ? '取消暂停' : '恢复开局'
    : inHand ? '本手后暂停' : '暂停开局'

  return (
    <div className="flex items-center gap-1.5 text-xs">
      {isHost && (
        <button
          type="button"
          data-testid="table-pause-toggle"
          disabled={disconnected || state.pausePending}
          title={state.paused ? '允许继续开局，保留原有自动下一手设置' : '当前手牌正常结算，暂停后全桌都不能开新手牌'}
          onClick={() => setTablePaused(!state.paused)}
          className={`whitespace-nowrap rounded border px-2 py-1 font-semibold disabled:opacity-50 ${
            state.paused
              ? 'border-amber-300 bg-amber-300 text-black hover:brightness-110'
              : 'border-amber-400/50 bg-amber-500/10 text-amber-200 hover:bg-amber-500/20'
          }`}
        >
          {state.pausePending ? '已发送…' : pauseLabel}
        </button>
      )}
      <button
        type="button"
        aria-label="房间设置"
        aria-expanded={open}
        title={`主持人 · ${state.host}`}
        onClick={() => setOpen((v) => !v)}
        className="inline-flex items-center gap-1.5 rounded border border-primary/40 px-2 py-1 text-primary/90 hover:bg-primary/10"
      >
        房间设置
        <span data-testid="room-host" className="max-w-28 truncate text-amber-200">
          主持 · {isHost ? '我' : state.host}
        </span>
      </button>

      {open && (
        <div className="absolute right-2 top-full z-40 mt-1 max-h-[calc(100dvh-5rem)] w-80 max-w-[calc(100vw-1rem)] overflow-y-auto overscroll-contain rounded-xl border-2 border-primary/40 bg-black/90 p-3 shadow-2xl backdrop-blur-sm sm:right-4">
          <div className="mb-3 flex items-center justify-between">
            <p className="uppercase tracking-[0.2em] text-muted-foreground">房间设置</p>
            <button
              type="button"
              aria-label="关闭房间设置"
              onClick={() => setOpen(false)}
              className="px-1 text-base leading-none text-muted-foreground hover:text-primary"
            >
              ×
            </button>
          </div>

          <p className="mb-2 break-all text-amber-200">本桌主持人 · {state.host}</p>
          {isHost && candidates.length > 0 && (
            <div className="mb-3 flex gap-2">
              <select
                aria-label="选择接任主持人"
                className="min-w-0 flex-1 rounded border border-line bg-room p-2 text-ink"
                value={selected}
                onChange={(e) => setSuccessor(e.target.value)}
              >
                <option value="">选择接任成员</option>
                {candidates.map((nick) => <option key={nick} value={nick}>{nick}</option>)}
              </select>
              <button
                type="button"
                disabled={!selected || state.connection !== 'open'}
                onClick={() => { transferHost(selected); setSuccessor('') }}
                className="rounded border border-amber-400/50 px-3 text-amber-200 disabled:opacity-40"
              >
                移交主持
              </button>
            </div>
          )}
          <p className="mb-2 text-muted-foreground">
            当前:小盲 {state.smallBlind} / 大盲 {state.bigBlind} / 默认买入 {state.buyIn}
          </p>
          <p className="mb-3 text-muted-foreground">
            <span aria-live="polite" data-testid="cfg-active-range" className="mb-1 block text-sm font-semibold tabular-nums text-amber-200">
              {disconnected ? '上次买入范围' : '已生效买入范围'} {state.buyInMin.toLocaleString()}–{state.buyInMax.toLocaleString()}
            </span>
            <span className="mb-1 block">有筹码时可补到全桌最高筹码，不受买入上限限制。</span>
            7-2 奖励{state.sevenDeuce ? '开启' : '关闭'} · 自动下一手{state.autoNext ? '开启' : '关闭'}
          </p>

          {disconnected && <p role="status" className="mb-2 text-amber-200">连接中断，重连后才能保存房规。</p>}
          {!isHost ? (
            <p className="text-muted-foreground">{state.paused
              ? '暂停期间不能开新手牌，请等待主持人恢复开局。'
              : '主持人可以在两手之间修改房规。所有参局玩家准备后，任一准备好的玩家都可以开局。'}</p>
          ) : inHand ? (
            <p className="rounded bg-amber-500/15 px-3 py-2 text-amber-200">
              手牌进行中,等这手打完才能改。
            </p>
          ) : (
            <div className="space-y-3">
              <p className="rounded bg-amber-500/15 px-3 py-2 text-amber-200">
                修改房规会取消倒计时，所有参局玩家都要重新准备。
              </p>
              {/* 只有服务器广播对应字段的新值时才重置草稿。其他房规变动和保存被拒均保留输入。 */}
              <BuyInLimits
                key={`range-${state.buyInMin}-${state.buyInMax}`}
                min={state.buyInMin}
                max={state.buyInMax}
                defaultAmount={state.buyIn}
                disabled={disconnected}
              />
              <AmountSetting key={`default-${state.buyIn}`} current={state.buyIn} disabled={disconnected} />
              <AmountSetting key={`blind-${state.smallBlind}`} blind current={state.smallBlind} disabled={disconnected} />

              <div className="flex items-start justify-between gap-3 rounded border border-fuchsia-500/30 bg-fuchsia-500/5 px-3 py-2">
                <div>
                  <p className="font-semibold text-fuchsia-200">7-2 奖励</p>
                  <p className="mt-0.5 text-muted-foreground">
                    拿 7-2 赢下一手,桌上每个人付 2 个大盲({state.bigBlind * 2})
                  </p>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={state.sevenDeuce}
                  aria-label="7-2 奖励"
                  disabled={disconnected}
                  data-testid="seven-deuce-toggle"
                  onClick={() => setSevenDeuce(!state.sevenDeuce)}
                  className={`relative mt-0.5 h-5 w-9 shrink-0 rounded-full transition-colors ${state.sevenDeuce ? 'bg-fuchsia-500' : 'bg-white/20'}`}
                >
                  <span
                    className={`absolute top-0.5 h-4 w-4 rounded-full bg-white shadow transition-all ${state.sevenDeuce ? 'left-[18px]' : 'left-0.5'}`}
                  />
                </button>
              </div>

              <div className="flex items-start justify-between gap-3 rounded border border-amber-500/30 bg-amber-500/5 px-3 py-2">
                <div>
                  <p className="font-semibold text-amber-200">自动开下一手</p>
                  <p className="mt-0.5 text-muted-foreground">每手结束倒计时自动开局。关闭后，每手都要各自准备。</p>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={state.autoNext}
                  aria-label="自动开下一手"
                  disabled={disconnected}
                  data-testid="auto-next-toggle"
                  onClick={() => setAutoNext(!state.autoNext)}
                  className={`relative mt-0.5 h-5 w-9 shrink-0 rounded-full transition-colors ${state.autoNext ? 'bg-amber-500' : 'bg-white/20'}`}
                >
                  <span
                    className={`absolute top-0.5 h-4 w-4 rounded-full bg-white shadow transition-all ${state.autoNext ? 'left-[18px]' : 'left-0.5'}`}
                  />
                </button>
              </div>

            </div>
          )}
        </div>
      )}
    </div>
  )
}
