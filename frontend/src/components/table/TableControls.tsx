"use client"

import { useEffect, useRef, useState } from "react"
import { cn } from "@/lib/utils"
import { buyIn, playerAction, rabbitHunt, setReady, setSittingOut, startHand } from "@/store/actions"
import { actingPlayer, canStartHand, isMyTurn, myPlayer, mySeat, type RoomState } from "@/store/room"
import type { PlayerActionType } from "@/types/wire.gen"
import { playYourTurn } from "@/utils/sound"
import ActionPanel from "./ActionPanel"
import AllInDialog from "./AllInDialog"
import MemePicker from "./MemePicker"
import NextHandBar from "./NextHandBar"
import ShowCardsBar from "./ShowCardsBar"

interface Props {
  state: RoomState
  boardDone: boolean
  readyPlayers: number
  showingShowdown: boolean
  onHiddenChange: (hidden: boolean) => void
}

function BuyInBar({ state, seat }: { state: RoomState; seat: number }) {
  // 还没编辑时跟随主持人设置的默认值。清空或输入 0 时不能替用户买入默认金额。
  const [draft, setDraft] = useState<string | null>(null)
  const amount = draft === null ? state.buyIn : Number(draft)
  const valid = Number.isSafeInteger(amount) && amount >= state.buyInMin && amount <= state.buyInMax
  const canBuy = valid && !state.buyInPending && state.connection === "open"
  return (
    <div className="panel flex min-w-0 max-w-full items-center justify-center gap-1.5 p-1.5 max-sm:w-full sm:gap-2 sm:p-2">
      <input
        type="number"
        inputMode="numeric"
        aria-label="买入额"
        aria-describedby="buy-in-range"
        aria-invalid={!valid}
        min={state.buyInMin}
        max={state.buyInMax}
        step={1}
        value={draft ?? state.buyIn}
        onChange={(e) => setDraft(e.target.value)}
        className="num h-10 w-24 min-w-0 rounded-lg border border-line bg-room px-2 text-lg font-semibold text-ink focus:border-gold focus:outline-none max-sm:grow sm:w-28 sm:px-3"
      />
      <button
        type="button"
        onClick={() => { if (canBuy) buyIn(seat, amount) }}
        disabled={!canBuy}
        className="h-10 shrink-0 rounded-lg bg-gold px-3 font-condensed text-lg font-semibold text-[#1a1405] hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-40 sm:px-5"
      >
        买入
      </button>
      <span
        id="buy-in-range"
        data-testid="buy-in-range"
        className={cn("min-w-0 text-center text-xs tabular-nums", valid ? "text-muted-ink" : "text-[#ff9aa2]")}
      >
        {state.buyInMin.toLocaleString()}–<wbr />{state.buyInMax.toLocaleString()}
      </span>
    </div>
  )
}

/** 牌桌下方的控制区。直接使用本次渲染的回合标识，发送后等服务器裁定。 */
export default function TableControls({ state, boardDone, readyPlayers, showingShowdown, onHiddenChange }: Props) {
  const me = mySeat(state)
  const mine = myPlayer(state)
  const acting = actingPlayer(state)
  const gameStarted = state.handStatus !== null
  const isReady = me?.status === "ready_to_play" || me?.status === "playing"
  const sittingOut = me?.status === "sitting_out"
  const request = state.sitOutRequest
  const busy = request !== null && request !== "failed"
  const scheduled = state.sittingOutNext
  const allReady = canStartHand(state)
  /** 能看兔子牌:这手公共牌没发满就结束了(都弃了),还没人点过 */
  const canRabbit = !gameStarted && state.players.length > 0 && state.board.length < 5 && state.rabbit === null
  const callAmount = Math.max(0, state.lastBet - (mine?.bet_amount ?? 0))
  const showActions = gameStarted && !!mine && mine.status !== "folded" && !state.rit
  const myTurnId = boardDone && isMyTurn(state) && state.connection === "open" ? state.turnId : null
  const canAct = myTurnId !== null && !state.actionPending
  const [allIn, setAllIn] = useState<{ turnId: string; stack: number; total: number } | null>(null)
  // 只确认点击时看到的回合和金额。断线、超时或筹码变化后，旧的确认不能继续使用。
  const confirming = allIn && showActions && canAct && allIn.turnId === myTurnId &&
    mine && allIn.stack === mine.points && allIn.total === mine.bet_amount + mine.points
  useEffect(() => {
    if (allIn && !confirming) setAllIn(null)
  }, [allIn, confirming])
  const lastPrompt = useRef<string | null>(null)
  useEffect(() => {
    if (myTurnId && myTurnId !== lastPrompt.current) playYourTurn()
    lastPrompt.current = myTurnId
  }, [myTurnId])

  function act(action: PlayerActionType, amount?: number) {
    if (!canAct || !myTurnId || allIn) return
    // All-in 按钮、满额加注和用尽筹码的跟注都走同一个入口。
    if (action === "bet" && mine && mine.points > 0 && amount === mine.points + mine.bet_amount) {
      setAllIn({ turnId: myTurnId, stack: mine.points, total: amount })
      return
    }
    playerAction(myTurnId, action, amount)
  }

  return (
    <div
      data-testid="table-controls"
      data-action-pending={state.actionPending || undefined}
      className={cn(
        "w-full min-w-0 max-w-[1300px] shrink-0 gap-1 xl:gap-3",
        showActions ? "flex flex-col items-center xl:grid xl:grid-cols-[1fr_auto_1fr] xl:items-end" : "flex justify-center",
      )}
    >
      <div className={cn("flex min-w-0 max-w-full flex-wrap items-center justify-center gap-1.5 sm:gap-2", showActions && "xl:justify-start xl:justify-self-start")}>
        {!me && (
          <p className="rounded-lg border border-line bg-panel/90 px-3 py-2 text-sm text-muted-ink">
            观战中 · 点桌上空位入座
          </p>
        )}

        {/* 已入座但桌上没筹码:必须先买入才能准备(buy_in)。 */}
        {me && me.points === 0 && (!gameStarted || !mine) &&
          <BuyInBar key={me.seat_position} state={state} seat={me.seat_position} />}

        {/* 手牌进行中:只有单挑时能亮**一张**(可收回);不是单挑就灰着 */}
        {gameStarted && mine && mine.status !== "folded" && state.yourHoleCards && (
          <ShowCardsBar
            midHand
            lock={state.myShowLock}
            enabled={state.players.filter((p) => p.status !== "folded").length === 2}
            hole={state.yourHoleCards}
            shown={[
              (state.shownCards[state.me ?? ""]?.[0] ?? null) !== null,
              (state.shownCards[state.me ?? ""]?.[1] ?? null) !== null,
            ]}
          />
        )}

        {/* 手牌结束:亮牌 / 只亮一张 / 盖牌(不点就是盖牌) */}
        {/* 起身 / 暂离之后就没有了(服务器也不收) */}
        {!gameStarted && boardDone && mine && me && me.status !== "sitting_out" && state.yourHoleCards &&
          (state.lastResult !== null || showingShowdown) && (
          <ShowCardsBar
            hole={state.yourHoleCards}
            shown={[
              state.reveals.some((r) => r.nickname === state.me) || (state.shownCards[state.me ?? ""]?.[0] ?? null) !== null,
              state.reveals.some((r) => r.nickname === state.me) || (state.shownCards[state.me ?? ""]?.[1] ?? null) !== null,
            ]}
          />
        )}

        {/* 看剩余公共牌(兔子牌):都弃了、公共牌没发完,看看本来会发什么 */}
        {canRabbit && (
          <button
            type="button"
            data-testid="rabbit-hunt"
            onClick={rabbitHunt}
            title="看看这手没发出来的公共牌(全桌都看得到,只看不算)"
            className="h-10 rounded-lg border border-pink-300/50 bg-pink-500/10 px-3 text-sm font-semibold text-pink-200 hover:bg-pink-500/20"
          >
            看剩余公共牌
          </button>
        )}

        {/* 两手之间的倒计时:下一手 / +10 秒 */}
        {!gameStarted && !state.paused && state.nextHand && <NextHandBar nextHand={state.nextHand} me={state.me} />}

        {/* 表情(0126):坐着才能发 */}
        {me && <MemePicker onHiddenChange={onHiddenChange} />}

        {/* 局中仅切换下一手的暂离预约，保留本手行动资格。 */}
        {me && (
          <button
            type="button"
            data-testid="sit-out-toggle"
            onClick={() => setSittingOut(!sittingOut && !scheduled, me.seat_position)}
            disabled={busy || state.connection !== "open" || me.status === "offline"}
            aria-live="polite"
            title={scheduled ? "取消暂离，下一手继续参与" : sittingOut ? "回来接着打" : "暂离后不参与下一手，本手仍需正常操作"}
            className={cn(
              "h-10 whitespace-nowrap rounded-lg border px-2 text-xs font-semibold disabled:cursor-not-allowed sm:px-3",
              sittingOut || scheduled || busy ? "border-amber-400/60 bg-amber-500/15 text-amber-200 enabled:hover:bg-amber-500/25" : "border-line bg-panel/80 text-muted-foreground hover:text-ink",
            )}
          >
            {request === "cancelling" ? "取消中…" : scheduled ? (
              <>
                <span className="block text-[10px] leading-3">本手后暂离</span>
                <span className="block underline underline-offset-2">取消暂离</span>
              </>
            ) : request === "returning" ? "正在回来…" : request === "sent" ? "暂离请求已发送" : sittingOut ? "回来" : "暂离"}
          </button>
        )}
        {me && request === "failed" && <span role="alert" className="text-xs text-[#ff9aa2]">未发出，请重试</span>}
        {me && sittingOut && !busy && <span role="status" className="text-xs text-amber-200">已暂离</span>}

        {me && !gameStarted && !state.paused && !state.nextHand && !sittingOut && !busy && (
          <>
            {!isReady ? (
              <button
                type="button"
                data-testid="ready-toggle"
                onClick={() => setReady(true, me.seat_position, state.configVersion)}
                disabled={me.points === 0 || state.connection !== "open"}
                className="h-11 rounded-xl bg-call px-6 font-condensed text-lg font-semibold text-white shadow-[0_10px_20px_-10px_rgba(0,0,0,0.9)] hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-35 sm:h-12 sm:px-8 sm:text-xl"
              >
                Ready
              </button>
            ) : (
              <button
                type="button"
                data-testid="ready-toggle"
                onClick={() => setReady(false, me.seat_position, state.configVersion)}
                disabled={state.connection !== "open"}
                title="取消准备"
                className="h-11 whitespace-nowrap rounded-xl border border-call/60 bg-call/15 px-2 font-condensed text-base font-semibold text-call sm:h-12 sm:px-5 sm:text-lg"
              >
                ✓ 已准备
              </button>
            )}
            {state.requireManualStart && !isReady && (
              <span role="status" className="text-center text-xs text-amber-200 max-sm:basis-full sm:max-w-60">
                房规已更新，请确认房间设置后重新准备。
              </span>
            )}
            {isReady && readyPlayers >= 2 && !allReady && (
              <span className="text-center text-xs text-muted-foreground max-sm:basis-full sm:text-sm">等待其他在座玩家准备</span>
            )}
            {isReady && readyPlayers < 2 && (
              <span className="text-center text-xs text-muted-foreground max-sm:basis-full sm:text-sm">
                至少要 2 个准备好的玩家才能开局{process.env.NODE_ENV === "development" ? "。点右上角「AI 对手」加几个?" : "。"}
              </span>
            )}
            {allReady && (
              <button
                type="button"
                onClick={() => startHand(me.seat_position)}
                className="h-11 whitespace-nowrap rounded-xl bg-gold px-2 font-condensed text-base font-semibold text-[#1a1405] shadow-[0_10px_20px_-10px_rgba(0,0,0,0.9)] hover:brightness-110 sm:h-12 sm:px-8 sm:text-xl"
              >
                Start Game
              </button>
            )}
          </>
        )}
      </div>

      {/* 自己在这手里且没弃牌才给行动区;弃了牌就收起来。 */}
      {showActions && mine && (
        <ActionPanel
          myTurn={canAct}
          turnKey={state.turnId ?? ""}
          actingName={acting?.nickname ?? null}
          callAmount={callAmount}
          minRaiseTo={state.minRaiseTo}
          pot={state.pot}
          lastBet={state.lastBet}
          stack={mine.points}
          myBet={mine.bet_amount}
          bigBlind={state.bigBlind}
          raiseLevel={state.betLevel + 1}
          othersCanAct={state.players.some((p) => p.nickname !== state.me && p.status === "active")}
          onFold={() => act("fold")}
          onCheck={() => act("check")}
          // 筹码不够跟满:跟注就是全下(目标额 = 自己能到的最高额),不然服务器会拒「超过可用」
          onCall={() => act("bet", Math.min(state.lastBet, mine.points + mine.bet_amount))}
          // 留空就按服务器给的下限 min_raise_to,不用前端自编的式子(BUG-19)。
          onRaise={(to) => act("bet", to || state.minRaiseTo)}
          onAllIn={() => act("bet", mine.points + mine.bet_amount)}
        />
      )}
      {/* grid 右栏占位,让中间一栏真正居中 */}
      {showActions && <div className="hidden xl:block" />}
      {confirming && (
        <AllInDialog
          stack={allIn.stack}
          total={allIn.total}
          isCall={allIn.total <= state.lastBet}
          startedAt={state.turnStartedAt}
          timeout={state.actionTimeout}
          onCancel={() => setAllIn(null)}
          onConfirm={() => playerAction(allIn.turnId, "bet", allIn.total)}
        />
      )}
    </div>
  )
}
