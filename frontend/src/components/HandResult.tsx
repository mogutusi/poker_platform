'use client'

// winnings 是分得的主池和边池总额。这里只展示服务器分配结果，净盈亏以手牌记录为准。

import { useRoom } from '@/store/useRoom'
import type { NickAmount } from '@/types/wire.gen'

function Row({ entry, isMe }: { entry: NickAmount; isMe: boolean }) {
  return (
    <div className={['flex items-center justify-between gap-4 rounded-md px-2 py-1', isMe ? 'bg-gold/10' : ''].join(' ')}>
      <span className={isMe ? 'font-semibold text-gold' : 'text-ink'}>
        {entry.nickname}
        {isMe && <span className="ml-1 text-xs text-muted-ink">(你)</span>}
      </span>
      <span className="num text-base font-semibold">{entry.amount.toLocaleString('zh-CN')}</span>
    </div>
  )
}

export default function HandResult({ onDismiss }: { onDismiss: () => void }) {
  const state = useRoom()
  const result = state.lastResult
  if (!result) return null

  const { winnings, refunds } = result
  const myShare = winnings.find((w) => w.nickname === state.me)
  const participated = state.players.some((p) => p.nickname === state.me)

  return (
    <div role="status" className="panel deal-in w-72 p-4">
      <div className="mb-2 flex items-center justify-between">
        <p className="text-sm font-semibold text-muted-ink">本手结算</p>
        {state.secondBoard.length > 0 && <span className="ml-2 mr-auto text-xs text-gold">两次合计</span>}
        <button
          type="button"
          aria-label="关闭结算"
          onClick={onDismiss}
          className="rounded px-2 text-lg leading-none text-muted-ink hover:text-ink"
        >
          ×
        </button>
      </div>

      <p className="font-condensed text-xl font-semibold">
        {myShare ? (
          <span>你分得底池 <span className="num text-gold">{myShare.amount.toLocaleString('zh-CN')}</span></span>
        ) : (
          <span className="text-muted-ink">{participated ? '你未分得底池' : '底池分配'}</span>
        )}
      </p>
      <p className="mb-2 mt-1 text-xs leading-relaxed text-muted-ink">
        分配金额含本人投入，净盈亏见手牌记录。
        {(state.sevenDeuce || state.bounty) && <span className="block">7-2 奖励与扣款另计。</span>}
      </p>

      <div className="space-y-1 text-sm">
        {winnings.map((w) => (
          <Row key={`w-${w.nickname}`} entry={w} isMe={w.nickname === state.me} />
        ))}
      </div>

      {refunds.length > 0 && (
        <>
          <p className="mb-1 mt-3 text-xs text-muted-ink">退还无人跟注的筹码</p>
          <div className="space-y-1 text-sm">
            {refunds.map((r) => (
              <Row key={`r-${r.nickname}`} entry={r} isMe={r.nickname === state.me} />
            ))}
          </div>
        </>
      )}
    </div>
  )
}
