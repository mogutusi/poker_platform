"use client"

import * as AlertDialog from "@radix-ui/react-alert-dialog"
import TurnClock from "./TurnClock"

interface Props {
  stack: number
  total: number
  isCall: boolean
  startedAt: number | null
  timeout: number
  onCancel: () => void
  onConfirm: () => void
}

export default function AllInDialog({ stack, total, isCall, startedAt, timeout, onCancel, onConfirm }: Props) {
  return (
    <AlertDialog.Root open onOpenChange={(open) => { if (!open) onCancel() }}>
      <AlertDialog.Portal>
        <AlertDialog.Overlay className="fixed inset-0 z-[100] bg-black/50" />
        <AlertDialog.Content className="fixed left-1/2 top-1/2 z-[101] max-h-[95dvh] w-[min(22rem,92vw)] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-2xl border border-amber-400/35 bg-panel p-5 text-ink shadow-2xl">
          <AlertDialog.Title className="text-lg font-bold">
            {isCall ? "确认全下跟注？" : "确认全下？"}
          </AlertDialog.Title>
          <AlertDialog.Description className="mt-2 text-sm text-muted-ink">
            将投入剩余全部筹码 <strong className="num text-xl text-gold">{stack.toLocaleString()}</strong>
            {total > stack && <span className="mt-1 block">含已下注的 {(total - stack).toLocaleString()}，本轮共 {total.toLocaleString()}。</span>}
          </AlertDialog.Description>
          {startedAt !== null && <TurnClock className="mt-3" startedAt={startedAt} total={timeout} />}
          <div className="mt-4 grid grid-cols-2 gap-3">
            <AlertDialog.Cancel className="h-11 rounded-xl border border-line bg-panel-raised font-semibold hover:brightness-125 focus-visible:outline-2 focus-visible:outline-gold">
              取消
            </AlertDialog.Cancel>
            <AlertDialog.Action
              data-testid="confirm-all-in"
              onClick={onConfirm}
              className="h-11 rounded-xl bg-red-700 font-bold text-white hover:bg-red-600 focus-visible:outline-2 focus-visible:outline-gold"
            >
              确认全下
            </AlertDialog.Action>
          </div>
        </AlertDialog.Content>
      </AlertDialog.Portal>
    </AlertDialog.Root>
  )
}
