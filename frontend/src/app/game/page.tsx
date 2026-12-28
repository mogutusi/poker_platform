"use client"

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react"
import { useRouter, useSearchParams } from "next/navigation"
import PlayerInfoCard from "@/components/PlayerInfoCard"
import PokerCard from "@/components/PokerCard"
import ConnectionBanner from "@/components/ConnectionBanner"
import FreeEntryVote from "@/components/FreeEntryVote"
import RoomConfig from "@/components/RoomConfig"
import HandResult from "@/components/HandResult"
import AiPlayers from "@/components/AiPlayers"
import ActionPanel from "@/components/table/ActionPanel"
import TurnClock from "@/components/table/TurnClock"
import RunItTwice from "@/components/table/RunItTwice"
import TableNotices from "@/components/table/TableNotices"
import ChipRequests from "@/components/admin/ChipRequests"
import RequestChips from "@/components/RequestChips"
import ShowCardsBar from "@/components/table/ShowCardsBar"
import BustedPrompt from "@/components/table/BustedPrompt"
import FlyingCard from "@/components/table/FlyingCard"
import NextHandBar from "@/components/table/NextHandBar"
import { zhHandName } from "@/utils/handName"
import ChipLedger from "@/components/admin/ChipLedger"
import { ChipStack, FlyingChips } from "@/components/table/Chips"
import { TABLE_ASPECT, TABLE_SEAT_SPOTS, cardsAbove } from "@/components/tableSeats"
import { ALLIN_CLASS, levelClass, levelName } from "@/components/table/betLevel"
import { positionNames } from "@/utils/positions"
import {
  playCheck,
  playChips,
  playChipSweep,
  playDeal,
  playFold,
  playGatherAndFlop,
  playHoleDeal,
  playHoleReveal,
  playTurnRiver,
  playYourTurn,
} from "@/utils/sound"
import SoundControl from "@/components/table/SoundControl"
import MemePicker from "@/components/table/MemePicker"
import SeatMeme from "@/components/table/SeatMeme"
import { formatChips } from "@/utils/poker"
import { TABLE_ROOM, roomLabel } from "@/transport/config"
import TableScene from "@/components/table/TableScene"
import { cn } from "@/lib/utils"
import { toUiCards } from "@/utils/card"
import type { Card as UiCard } from "@/types/poker"
import type { Card as WireCard } from "@/types/wire.gen"
import { getSession } from "@/transport/session"
import { useRoom } from "@/store/useRoom"
import { actingPlayer, clearBustPrompt, clearError, clearResult, getRoomState, isMyTurn, myPlayer, mySeat, type LastAction } from "@/store/room"
import { errorText } from "@/utils/errorText"
import {
  bet,
  buyIn,
  check,
  closeRoom,
  enterRoom,
  fold,
  leaveRoom,
  loadChipRequests,
  rabbitHunt,
  setReady,
  setSittingOut,
  sitDown,
  openFreeEntryVote,
  startHand,
} from "@/store/actions"

/** 底池画在桌心、公共牌正上方(% of the table box)。 */
const POT_SPOT = { left: 50, top: 36 }
/** 牌桌盒子宽度:高度用满页头 + 操作区之外剩下的(≈ 220px),不超过这一栏(背景层的影子盒子用同一个式子) */
const TABLE_BOX_WIDTH = `min(100%, calc((100vh - 220px) * ${TABLE_ASPECT.toFixed(4)}))`

/**
 * 座位旁的动作气泡:文案 + 颜色。加注按本街第几注越来越红:Bet → Raise → 3-Bet → 4-Bet → All-in。
 */
function actionBubble(a: LastAction): { text: string; cls: string } {
  switch (a.kind) {
    case "fold":
      return { text: "Fold", cls: "bg-slate-600/90 text-slate-100" }
    case "check":
      return { text: "Check", cls: "bg-sky-700/90 text-white" }
    case "call":
      return { text: `Call ${a.amount}`, cls: "bg-emerald-600/90 text-white" }
    case "allin":
      return { text: `All-in ${a.amount}`, cls: ALLIN_CLASS }
    default:
      return { text: `${levelName(a.level)} ${a.amount}`, cls: levelClass(a.level) }
  }
}

/** 协议牌的短码,如 "Th";比对摊牌用到的 5 张时用(服务器给的 best_cards 也是协议牌)。 */
function cardCode(c: { rank: string; suit: string }): string {
  return c.rank + c.suit
}

// useSearchParams 让这棵子树只能在客户端渲染,Next 15 要求它落在 Suspense 边界内,
// 否则整页预渲染报错。故拆成「内层用 searchParams + 外层给边界」两段。
function GameView() {
  const router = useRouter()
  const searchParams = useSearchParams()
  const roomId = searchParams.get("room") || TABLE_ROOM

  // 全部牌局状态来自服务器。这一页不发牌、不推进街道、不算底池(见 docs/architecture.md 不变量 1)。
  const state = useRoom()
  const [buyInAmount, setBuyInAmount] = useState<number>(0)
  const [hideMemes, setHideMemes] = useState(false) // 「屏蔽别人的表情」(0126,存在这台浏览器)

  useEffect(() => {
    if (!getSession()) {
      router.replace("/")
      return
    }
    let cancelled = false
    // 被顶替 / 会话失效时带上原因跳回登录页,让人知道自己为什么被踢出来(见 transport/ws.ts)。
    void enterRoom(roomId, (reason) => router.replace(`/?reason=${reason}`), () => cancelled).catch(() => {
      if (!cancelled) router.replace("/")
    })
    return () => {
      cancelled = true
      closeRoom()
    }
  }, [roomId, router])

  const me = mySeat(state)
  const mine = myPlayer(state)

  // 从大厅点了某个空座进来(?seat=N):进房拿到快照后替你坐下一次。座位已被别人占了就不动,留在观战。
  const wantSeat = Number(searchParams.get("seat")) || null
  const autoSeated = useRef(false)
  useEffect(() => {
    if (autoSeated.current || !wantSeat || state.room !== roomId || !state.me || me) return
    autoSeated.current = true
    if (!state.seats.some((s) => s.seat_position === wantSeat - 1)) sitDown(wantSeat - 1, false)
  }, [wantSeat, state.room, state.me, state.seats, roomId, me])
  const myTurn = isMyTurn(state)
  const acting = actingPlayer(state)
  const gameStarted = state.handStatus !== null
  /**
   * 结算展示期:手牌已经结束,但摊牌结果还留在桌上,直到下一手开始。
   *
   * `hand_show_down` 与 `hand_ended` 是**同一批事件**(服务端 `_settle_and_end` 一次产出),
   * 所以只按 `gameStarted` 渲染的话,亮出来的牌在 6 毫秒后就随整桌一起卸载(0105 实测)。
   *
   * 判据用 `reveals` 而不是另立一个状态:它只由 `hand_show_down` 写入,而清空它的只有 `hand_started`、
   * `state_snapshot` 与 `resetRoom`(离房/失去鉴权,见 store/room.ts)——全都意味着「没有上一手可看了」。
   * 所以「非空」精确等于「这一手摊过牌且新一手还没开始」。
   */
  /** 两手之间有人主动亮了牌(0116),或 7-2 领奖亮牌:这时也要把桌上的牌留着给人看 */
  const anyShown = Object.keys(state.shownCards).length > 0
  const showingShowdown = !gameStarted && (state.reveals.length > 0 || anyShown || state.rabbit !== null)
  /** 兔子牌那几张(画在没发出来的公共牌槽位上,半透明 + 虚线框,和真发的牌分开) */
  const rabbitCards = useMemo(() => (state.rabbit ? toUiCards(state.rabbit.cards) : []), [state.rabbit])
  /** 能看兔子牌:这手公共牌没发满就结束了(都弃了),还没人点过 */
  const canRabbit = !gameStarted && state.players.length > 0 && state.board.length < 5 && state.rabbit === null
  /**
   * 上一手留在桌上(0119):手牌结束到下一手发牌之间,公共牌、谁弃了牌都照旧摆着(等下一手时看得到上一手怎么结束的)。
   * `players` 只在新一手 / 快照时换掉,hand_ended 不清,所以「有 players 且没在打」= 刚打完一手。
   */
  const lastHandOnTable = !gameStarted && state.players.length > 0
  /** 桌上「有一手牌可谈」没有:进行中的手牌,或上一手还摆着。牌面、Folded 标与变暗都跟它走。 */
  const tableCardsVisible = gameStarted || showingShowdown || lastHandOnTable

  /** 把服务器的座位/玩家投影成这一页 JSX 期望的形状。空座渲染成「可入座」。 */
  const seats = useMemo(() => {
    // 在手玩家的实时筹码。合并口径照抄服务器自己的快照投影(reduce.py `_state_snapshot`):
    // **在手取 Player.points,不在手取 Seat.points**(BUG-20)。结算展示期显示 hand_ended.stacks 写进 seats 的值。
    const inHand = new Map(gameStarted ? state.players.map((p) => [p.nickname, p.points]) : [])
    return Array.from({ length: state.maxSeats }, (_, i) => {
      const seatView = state.seats.find((s) => s.seat_position === i)
      const player = seatView
        ? {
            id: seatView.nickname === state.me ? "current" : seatView.nickname,
            name: seatView.nickname,
            points: inHand.get(seatView.nickname) ?? seatView.points,
            isReady: seatView.status === "ready_to_play" || seatView.status === "playing",
          }
        : undefined
      // 欠一个入局盲(new_here):服务器给的事实,只做展示——「能不能免」由服务器裁决。
      const owesEntry = seatView?.new_here === true
      return { number: i + 1, player, isButton: i === state.buttonPosition, owesEntry }
    })
  }, [state.maxSeats, state.seats, state.me, state.buttonPosition, state.players, gameStarted])

  // 欠入局盲的人(= 免盲投票的候选)。纯展示派生,值来自服务器的 new_here,不复算资格。
  const entryOwers = useMemo(
    () => seats.filter((s) => s.player && s.owesEntry).map((s) => s.player!.name),
    [seats],
  )
  const currentPlayers = useMemo(() => seats.filter((s) => s.player).length, [seats])
  const readyPlayers = useMemo(() => seats.filter((s) => s.player?.isReady).length, [seats])
  // 开一手至少要 2 个准备好的玩家(服务器规则,一个人没法打)。只剩自己时不给开局按钮,改提示去加 AI。
  const allReady = readyPlayers >= 2 && readyPlayers === currentPlayers
  const isReady = me?.status === "ready_to_play" || me?.status === "playing"

  const communityCards = useMemo(() => toUiCards(state.board), [state.board])

  /**
   * 发公共牌的节奏,像真牌桌:翻牌一次三张,停一下再转牌,再停一下河牌。服务器在全下跑牌时会
   * 一次给齐 5 张,这里也照样一街一街地亮。只是**延后显示**服务器已经给的牌,不改内容。
   * 牌没亮完之前:不给行动按钮、不亮对手底牌、不弹结算,免得画面跑到牌前面。
   */
  const [shownBoard, setShownBoard] = useState(state.board.length)
  useEffect(() => {
    const len = state.board.length
    if (len < shownBoard) {
      setShownBoard(len) // 新一手 / 快照:直接对齐
      return
    }
    if (len === shownBoard) return
    const next = shownBoard < 3 ? 3 : shownBoard + 1
    const t = setTimeout(() => setShownBoard(Math.min(next, len)), shownBoard === 0 ? 650 : 1000)
    return () => clearTimeout(t)
  }, [state.board.length, shownBoard])
  /**
   * 发两次时的第二块公共牌:第一块亮完,停一下,再把第二块(共用已发的牌,只补新发的)亮出来。
   * 结算、筹码动画都等两块都亮完。
   */
  const [shownSecond, setShownSecond] = useState(false)
  const firstDone = shownBoard >= state.board.length
  useEffect(() => {
    if (state.secondBoard.length === 0) {
      setShownSecond(false)
      return
    }
    if (!firstDone) return
    const t = setTimeout(() => setShownSecond(true), 1200)
    return () => clearTimeout(t)
  }, [state.secondBoard, firstDone])
  const boardDone = firstDone && (state.secondBoard.length === 0 || shownSecond)
  /**
   * 输光提示(0128):服务器在手牌结算时就发了,但画面上公共牌还在一张张发(全下跑牌 / 发两次)。
   * 等牌全部亮完(两块都亮完)再停 1 秒才弹,别抢在河牌前面。只看「有没有提示」,不看提示对象——
   * 点「补充筹码」后服务器会重发一次(3 分钟),那时不能再藏 1 秒。
   */
  const hasBustPrompt = state.bustPrompt !== null
  const [bustReady, setBustReady] = useState(false)
  useEffect(() => {
    if (!hasBustPrompt) {
      setBustReady(false)
      return
    }
    if (!boardDone || bustReady) return
    const t = setTimeout(() => setBustReady(true), 1000)
    return () => clearTimeout(t)
  }, [hasBustPrompt, boardDone, bustReady])
  const secondCards = useMemo(() => toUiCards(state.secondBoard), [state.secondBoard])
  /** 第二块里哪几张是新发的(与第一块不同的那几张),只有它们做发牌动画 */
  const ritBase = useMemo(() => {
    let i = 0
    while (i < state.secondBoard.length && i < state.board.length && cardCode(state.secondBoard[i]) === cardCode(state.board[i])) i++
    return i
  }, [state.secondBoard, state.board])

  /** 这一手每个人的位置(BTN / SB / BB / UTG … CO),按实际发到牌的人数和庄位算,纯展示。 */
  const positions = useMemo(
    () =>
      tableCardsVisible
        ? positionNames(state.players.map((p) => p.seat_position), state.buttonPosition, state.maxSeats)
        : new Map<number, string>(),
    [tableCardsVisible, state.players, state.buttonPosition, state.maxSeats],
  )

  // ── 音效:下注/跟注的筹码声、过牌敲桌、弃牌、发牌、轮到自己的提示音 ──
  const prevActions = useRef(state.lastActions)
  useEffect(() => {
    const prev = prevActions.current
    prevActions.current = state.lastActions
    for (const [nick, a] of Object.entries(state.lastActions)) {
      const before = prev[nick]
      if (before && before.kind === a.kind && before.amount === a.amount) continue
      if (a.kind === "fold") playFold()
      else if (a.kind === "check") playCheck()
      else playChips(a.amount, state.bigBlind)
    }
  }, [state.lastActions, state.bigBlind])
  // 公共牌的声音:翻牌那一下在街变的时候就放了(收筹码 + 发翻牌是一段录音,见下面收筹码的 effect),
  // 这里只管转牌 / 河牌;全下后一次跑完的牌面(没有正常的街变)翻牌也在这里补上。
  const prevShown = useRef(shownBoard)
  const flopSoundAt = useRef(0)
  useEffect(() => {
    const prev = prevShown.current
    prevShown.current = shownBoard
    if (shownBoard <= prev) return
    if (prev < 3 && shownBoard >= 3 && Date.now() - flopSoundAt.current > 2500) playGatherAndFlop()
    if (shownBoard > 3 && shownBoard > Math.max(prev, 3)) playTurnRiver()
  }, [shownBoard])
  // 发两次:第二块的牌亮出来时也响一下
  useEffect(() => {
    if (shownSecond) playTurnRiver()
  }, [shownSecond])
  const hadHole = useRef(false)
  const lastDealAt = useRef(-1e9)
  useEffect(() => {
    const has = state.yourHoleCards !== null
    // 正常开局时发牌声由发牌动画逐张放(见上面的 deal);这里只管没有动画的情况(比如重连拿到快照)
    // 新开一手有发牌动画(自带发底牌的录音):底牌常常比 hand_started 晚一条消息到,
    // 所以「刚开始发牌(3 秒内)」或「这一下就是开局」都不再另外放声音;只有重连拿快照这种没动画的才放
    const freshDeal = (gameStarted && wasStarted.current === false) || performance.now() - lastDealAt.current < 3000
    if (has && !hadHole.current && !freshDeal) playDeal(2)
    hadHole.current = has
  }, [state.yourHoleCards, gameStarted])

  /**
   * 视角:不管坐哪个座位,自己总画在正下方那把椅子(6 号位的点位),其余座位按顺时针顺序跟着转。
   * 只转**画的位置**;座位号(data-seat、入座 N)仍是服务器的 seat_position + 1。
   */
  const mySeatNumber = me ? me.seat_position + 1 : null
  const spotOf = useCallback(
    (seatNumber: number) => {
      const n = state.maxSeats
      const shown = mySeatNumber !== null && n === 9 ? ((seatNumber - mySeatNumber + 5 + 9) % 9) + 1 : seatNumber
      return TABLE_SEAT_SPOTS[shown] ?? { left: 50, top: 50 }
    },
    [state.maxSeats, mySeatNumber],
  )

  // ── 发牌动画(0122,GG 那样):每手开始,牌背从桌心飞到每个人面前——从庄位左手边开始顺时针,
  // 一人一张发两圈。每个座位上的牌在它那张飞到的那一刻才出现。纯展示,底牌早就由服务器私发到了。
  const DEAL_FROM = { left: 50, top: 42 }
  const DEAL_GAP = 70 // 相邻两张起飞的间隔(ms)
  const DEAL_DUR = 320 // 一张牌飞多久(ms)
  const [deal, setDeal] = useState<{ id: number; seats: number[]; start: number } | null>(null)
  const [dealNow, setDealNow] = useState(0)
  const wasStarted = useRef<boolean | null>(null)
  useEffect(() => {
    const prev = wasStarted.current
    wasStarted.current = gameStarted
    // 只在「没在打 → 开了一手」时发;进房时拿到的快照(手牌已经在打)不重播
    if (prev !== false || !gameStarted || state.players.length === 0) return
    const n = state.maxSeats
    const from = (seat: number) => (seat - state.buttonPosition - 1 + n) % n
    const seats = state.players.map((p) => p.seat_position).sort((a, b) => from(a) - from(b))
    setDealNow(0)
    lastDealAt.current = performance.now()
    setDeal({ id: Date.now(), seats, start: performance.now() })
  }, [gameStarted, state.players, state.maxSeats, state.buttonPosition])
  useEffect(() => {
    if (!deal) return
    const cards = deal.seats.length * 2
    const total = (cards - 1) * DEAL_GAP + DEAL_DUR
    let raf = 0
    playHoleDeal(total) // 发底牌的声音和发牌动画一样长:人少就截短,满桌就循环,最后一张落地时收住
    // 自己的两张落地、翻成正面的那一刻,再响一下翻牌声
    const myIdx = me ? deal.seats.indexOf(me.seat_position) : -1
    const reveal =
      myIdx >= 0 ? setTimeout(playHoleReveal, (deal.seats.length + myIdx) * DEAL_GAP + DEAL_DUR) : undefined
    const step = () => {
      const t = performance.now() - deal.start
      setDealNow(t)
      if (t < total + 40) raf = requestAnimationFrame(step)
      else setDeal(null)
    }
    raf = requestAnimationFrame(step)
    return () => {
      cancelAnimationFrame(raf)
      if (reveal) clearTimeout(reveal)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 只在新的一次发牌时启动;me 在发牌期间不变
  }, [deal])
  /** 这个座位的第 k 张(0 / 1)落地了没有:没在发牌就都算落地 */
  const cardLanded = (seatPos: number, k: number) => {
    if (!deal) return true
    const i = deal.seats.indexOf(seatPos)
    if (i < 0) return true
    return dealNow >= (k * deal.seats.length + i) * DEAL_GAP + DEAL_DUR
  }
  /** 一张牌飞到哪:自己的牌画在自己信息条上方,别人的画在信息条下方 */
  const dealTarget = (seatPos: number) => {
    const spot = spotOf(seatPos + 1)
    const up = (me && seatPos === me.seat_position) || cardsAbove(spot)
    return { left: spot.left, top: spot.top + (up ? -9 : 7) }
  }
  /** 别人在这手里、没摊牌时座位上画的两张牌背(只占位,画的是牌背) */
  const backPair = useMemo(() => toUiCards([{ rank: "A", suit: "s" } as WireCard, { rank: "A", suit: "s" } as WireCard]), [])
  /**
   * 还是盲注的那份下注标出来(SB 蓝 / BB 紫),和主动下注区分开:翻牌前、这个人还没自己行动过、
   * 位置是小盲/大盲。纯展示,金额照服务器的 bet_amount。
   */
  const blindTag = (p: { nickname: string; seat_position: number }): "SB" | "BB" | undefined => {
    if (state.handStatus !== "pre_flop" || state.lastActions[p.nickname]) return undefined
    const pos = positions.get(p.seat_position)
    if (pos === "SB" || pos === "BTN/SB") return "SB"
    if (pos === "BB") return "BB"
    return undefined
  }

  /** 下注筹码摆在座位与桌心之间;正下方那个座位手里有大牌,筹码再往里放一点。 */
  const betSpotOf = useCallback(
    (seatNumber: number) => {
      const s = spotOf(seatNumber)
      const k = s.top > 80 && Math.abs(s.left - 50) < 5 ? 0.5 : 0.42
      return { left: s.left + (50 - s.left) * k, top: s.top + (50 - s.top) * k }
    },
    [spotOf],
  )

  /** 自己的底牌(`your_hole_cards` 私发给本人)。别人的牌只可能来自摊牌,见 `revealedHands`。 */
  const myHand = useMemo(
    () => (mine && state.yourHoleCards ? toUiCards(state.yourHoleCards) : null),
    [mine, state.yourHoleCards],
  )

  /**
   * 摊牌亮出来的底牌,**按昵称索引**。结算展示期跨越两手之间,那段时间座位会易主,
   * 按座位号索引就会把上一手某人的底牌挂到新占座的人名下。昵称全局唯一且房内不可改名。
   */
  const revealedHands = useMemo(() => {
    // 值:两张牌 + 哪张还扣着(两手之间可以只亮一张,0116)。摊牌自动亮的两张都朝上。
    const byNick = new Map<string, { cards: UiCard[]; hidden: [boolean, boolean] }>()
    for (const [nick, pair] of Object.entries(state.shownCards)) {
      const known = pair.find((c) => c !== null)
      if (!known) continue
      // 扣着的那张不会画出牌面(isHidden 画牌背),随便拿亮着的那张占位
      byNick.set(nick, { cards: toUiCards([pair[0] ?? known, pair[1] ?? known]), hidden: [pair[0] === null, pair[1] === null] })
    }
    for (const r of state.reveals) byNick.set(r.nickname, { cards: toUiCards(r.hole_cards), hidden: [false, false] })
    return byNick
  }, [state.reveals, state.shownCards])

  /**
   * 摊牌时每个亮牌者的「这手牌」:用到的 5 张 + 名称(服务器算的,见 service/app/core/deck.py best_hand)。
   * 公共牌上高亮的是赢家那 5 张(平分时取第一个赢家)。牌用协议里的「点数+花色」比对,如 "Th"。
   */
  const madeHands = useMemo(() => {
    const byNick = new Map<string, { best: Set<string>; best2: Set<string>; name: string; name2: string }>()
    for (const r of state.reveals) {
      if (r.hand_name)
        byNick.set(r.nickname, {
          best: new Set((r.best_cards ?? []).map(cardCode)),
          best2: new Set((r.best_cards2 ?? []).map(cardCode)),
          name: r.hand_name,
          name2: r.hand_name2 ?? "",
        })
    }
    return byNick
  }, [state.reveals])
  const showMadeHands = showingShowdown && boardDone && madeHands.size > 0
  const showdownWinner = useMemo(() => {
    const won = new Map((state.lastResult?.winnings ?? []).map((w) => [w.nickname, w.amount]))
    let best: string | null = null
    for (const r of state.reveals) if ((won.get(r.nickname) ?? 0) > (best ? (won.get(best) ?? 0) : 0)) best = r.nickname
    return best
  }, [state.reveals, state.lastResult])
  /**
   * 每块牌面高亮谁的 5 张:服务器给的那块牌面上牌力最大的人(发两次时两块各一个);旧服务器没给就退回分钱最多的人。
   * 共用的那几张公共牌:在任一块赢家的 5 张里就亮。
   */
  const winner1 = state.boardWinners[0] ?? showdownWinner
  const winner2 = state.boardWinners2[0] ?? null
  const best1 = winner1 ? madeHands.get(winner1)?.best : undefined
  const best2 = winner2 ? madeHands.get(winner2)?.best2 : undefined
  const isBoardWinner = (nick: string) =>
    state.boardWinners.includes(nick) || state.boardWinners2.includes(nick) || (state.boardWinners.length === 0 && nick === showdownWinner)
  const twice = state.secondBoard.length > 0
  /** 一张牌在摊牌高亮里的样子:在这手牌里 → 抬起 + 发光;不在 → 压暗。不在摊牌 → 不动。 */
  const madeClass = (inHand: boolean) =>
    !showMadeHands
      ? ""
      : inHand
        ? "-translate-y-1.5 ring-2 ring-amber-300 shadow-[0_0_14px_rgba(251,191,36,0.8)] transition-all duration-500"
        : "brightness-[0.55] transition-all duration-500"

  const pot = state.pot

  // ── 筹码动画:换街时各家下注滑进底池;结算时底池滑向赢家。纯展示,金额都是服务器给的。 ──
  type Flight = { id: number; from: { left: number; top: number }; to: { left: number; top: number }; amount: number; delay: number }
  const [flights, setFlights] = useState<Flight[]>([])
  const flightId = useRef(0)
  const launch = useCallback((items: Omit<Flight, "id">[]) => {
    if (items.length === 0) return
    const withIds = items.map((f) => ({ ...f, id: ++flightId.current }))
    setFlights((cur) => [...cur, ...withIds])
    const ids = new Set(withIds.map((f) => f.id))
    const longest = Math.max(...items.map((f) => f.delay)) + 900
    setTimeout(() => setFlights((cur) => cur.filter((f) => !ids.has(f.id))), longest)
  }, [])

  const prevBets = useRef<{ status: string | null; bets: { seat: number; amount: number }[] }>({ status: null, bets: [] })
  useEffect(() => {
    const prev = prevBets.current
    if (prev.status !== null && prev.status !== state.handStatus && prev.bets.length > 0) {
      if (state.handStatus === "flop") {
        // 去翻牌:一段录音,先收筹码进池、再滑出翻牌(翻牌 650ms 后亮出,和录音里发牌那段对上)
        playGatherAndFlop()
        flopSoundAt.current = Date.now()
      } else {
        playChipSweep(prev.bets.reduce((n, b) => n + b.amount, 0), state.bigBlind)
      }
      launch(prev.bets.map((b, i) => ({ from: betSpotOf(b.seat), to: POT_SPOT, amount: b.amount, delay: i * 40 })))
    }
    prevBets.current = {
      status: state.handStatus,
      bets: state.handStatus === null ? [] : state.players.filter((p) => p.bet_amount > 0).map((p) => ({ seat: p.seat_position + 1, amount: p.bet_amount })),
    }
  }, [state.handStatus, state.players, state.bigBlind, betSpotOf, launch])

  const paidResult = useRef<unknown>(null)
  useEffect(() => {
    const result = state.lastResult
    if (!result || !boardDone || paidResult.current === result) return
    paidResult.current = result
    setTimeout(() => playChipSweep(result.winnings.reduce((n, w) => n + w.amount, 0), state.bigBlind), 450)
    launch(
      result.winnings
        .map((w) => {
          const seat = state.seats.find((s) => s.nickname === w.nickname)
          return seat ? { from: POT_SPOT, to: spotOf(seat.seat_position + 1), amount: w.amount, delay: 450 } : null
        })
        .filter((f): f is Omit<Flight, "id"> => f !== null),
    )
  }, [state.lastResult, boardDone, state.seats, state.bigBlind, spotOf, launch])
  /** 本街还要补多少才跟上。服务器给的 last_bet 是本街目标额,减掉自己已投入的。 */
  const callAmount = Math.max(0, state.lastBet - (mine?.bet_amount ?? 0))
  const currentPlayerFolded = mine?.status === "folded"
  // 「发两次」表态期间没人能下注:收起行动区,让位给表态面板
  const showActions = gameStarted && !!mine && !currentPlayerFolded && !state.rit
  /** 每次轮到新的人行动就变,让加注框回到服务器给的下限。 */
  const turnKey = `${state.handStatus}-${state.actingPosition}-${state.lastBet}-${state.pot}`

  // 座位号在界面上是 1 起,协议里是 0 起,交界处统一在这里换算。
  const handleSeatClick = (seatNumber: number) => {
    if (me || state.seats.some((s) => s.seat_position === seatNumber - 1)) return
    sitDown(seatNumber - 1, false)
  }

  const buyInValue = buyInAmount || state.buyIn
  const buyInOk = buyInValue >= state.buyInMin && buyInValue <= state.buyInMax
  const handleBuyIn = () => {
    if (!me || !buyInOk) return
    buyIn(me.seat_position, buyInValue)
  }

  // 跟注、加注、all-in 在协议上都是 bet,区别只在金额,且 bet_amount 是**本街目标总额**而不是增量
  // (见 service/docs/rules.md ②)。按钮合法与否由服务器裁定,前端不预判。
  const canAct = myTurn && boardDone
  const wasMyTurn = useRef(false)
  useEffect(() => {
    if (canAct && !wasMyTurn.current) playYourTurn()
    wasMyTurn.current = canAct
  }, [canAct])

  // ── 两手之间(0117):服务器倒计时 15 秒自动开下一手(该打的人自动准备);全员点「下一手」就立刻开。
  // 不想打的点「暂离」(坐出),回来再点「回来」。这里不再自己发 ready / start_hand。
  const sittingOut = me?.status === "sitting_out"

  // 加筹码申请:进桌拉一次(管理员拉全部待批,别人拉自己那张),之后靠推送;每 20 秒补拉一次防漏
  useEffect(() => {
    if (!state.me) return
    const load = () => void loadChipRequests(state.isAdmin).catch(() => undefined)
    load()
    const t = setInterval(load, 20_000)
    return () => clearInterval(t)
  }, [state.me, state.isAdmin])

  const ifMyTurn = (fn: () => void) => () => {
    if (canAct && mine) fn()
  }

  // 输光的选择:筹码补上了、或者已经起身(不在座)就收起,免得以后重新坐下时又弹出来
  useEffect(() => {
    if (state.bustPrompt && (!me || me.points > 0)) clearBustPrompt()
  }, [state.bustPrompt, me])

  const handleLeave = () => {
    leaveRoom()
    closeRoom()
    router.replace("/lobby")
  }

  return (
    <div className="app-ui relative flex min-h-screen flex-col overflow-hidden bg-background text-foreground">
      {/* 背景花色,与大厅/登录页同一套 */}
      <div className="pointer-events-none absolute inset-0 opacity-10">
        <div className="absolute -top-4 left-10 text-8xl md:text-9xl float">♠</div>
        <div className="absolute top-20 right-10 text-7xl md:text-8xl float" style={{ animationDelay: "0.5s" }}>
          ♥
        </div>
        <div className="absolute bottom-24 left-6 text-7xl md:text-8xl float" style={{ animationDelay: "1s" }}>
          ♣
        </div>
        <div className="absolute -bottom-4 right-6 text-8xl md:text-9xl float" style={{ animationDelay: "1.5s" }}>
          ♦
        </div>
      </div>
      {/* ── 顶栏 ── */}
      <header className="relative z-40 flex items-center justify-between gap-4 border-b border-line/70 bg-room-deep/70 px-4 py-2.5 backdrop-blur md:px-6">
        <div className="flex min-w-0 items-center gap-4">
          {/*
            这一页唯一的出口,故意不放别的跳转。任何离开本页的导航都会断掉 ws,而在座时断线是按
            「保座 + 筹码锁在桌上」处理的,要等清理超时才释放;走这个按钮才是 LeaveRoom 那条干净路径。
          */}
          <button
            type="button"
            onClick={handleLeave}
            title="退分离桌回大厅:桌上筹码结算回全局积分,座位释放"
            className="flex items-center gap-1.5 rounded-lg border border-line bg-panel px-3 py-1.5 text-sm text-ink hover:border-muted-ink"
          >
            <span aria-hidden>‹</span> 离开牌桌
          </button>
          <div className="min-w-0">
            <p className="truncate font-condensed text-xl font-semibold leading-none text-ink">{roomLabel(state.room ?? roomId)}</p>
            <p className="mt-1 text-xs text-muted-ink">
              盲注 <span className="num text-ink">{state.smallBlind}/{state.bigBlind}</span>
              <span className="mx-2 text-line">|</span>
              在座 <span className="num text-ink">{currentPlayers}/{state.maxSeats}</span>
              <span className="mx-2 text-line">|</span>
              已准备 <span className="num text-ink">{readyPlayers}</span>
              <span className="mx-2 text-line">|</span>
              每步 <span className="num text-ink">{state.actionTimeout}s</span>
              {state.sevenDeuce && (
                <span data-testid="seven-deuce-on" className="ml-2 rounded bg-fuchsia-600/30 px-1.5 py-px font-semibold text-fuchsia-200">
                  7-2 奖励
                </span>
              )}
            </p>
          </div>
          {gameStarted ? (
            <span className="flex items-center gap-1.5 rounded-full bg-call/15 px-3 py-1 text-xs font-semibold text-call">
              <span className="h-1.5 w-1.5 rounded-full bg-call" /> In game
            </span>
          ) : (
            <span className="rounded-full bg-panel-raised px-3 py-1 text-xs text-muted-ink">等待开局</span>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-2">
          {/* 后端只回机器码,文案归前端映射(见 service/docs/error.md)。点一下消掉。 */}
          {state.lastError && (
            <button
              type="button"
              onClick={clearError}
              title={state.lastError.detail ?? state.lastError.code}
              data-testid="action-error"
              className="max-w-xs truncate rounded-lg border border-fold/50 bg-fold/15 px-3 py-1.5 text-xs font-semibold text-[#ff9aa2]"
            >
              {errorText(state.lastError.code)}
            </button>
          )}
          {/*
            开票入口:只要在两手之间就给,**不预判能不能成**。「有没有候选」(new_here)是服务器给的
            可靠事实,可以如实显示;「有没有合格投票人」是规则,前端不算,发出去让服务器裁决。
          */}
          {!state.freeEntryVote && me && state.handStatus === null && (
            <button
              type="button"
              onClick={openFreeEntryVote}
              data-testid="open-free-entry-vote"
              title={entryOwers.length > 0 ? `等入局:${entryOwers.join("、")}` : "当前没人在等入局,服务器多半会拒"}
              className="rounded-lg border border-line bg-panel px-3 py-1.5 text-xs text-ink hover:border-raise/60"
            >
              发起免盲投票{entryOwers.length > 0 ? `(${entryOwers.length} 人等入局)` : ""}
            </button>
          )}
          {/* 开发时才有:往这桌加 AI 对手,一个人也能打一手完整的牌(scripts/bots.mjs) */}
          {process.env.NODE_ENV === "development" && state.room && (
            <AiPlayers room={state.room} me={state.me} freeSeats={state.maxSeats - currentPlayers} />
          )}
          <SoundControl />
          {state.room && <RequestChips state={state} />}
          {state.isAdmin && state.room && <ChipLedger state={state} />}
          <RoomConfig />
        </div>
      </header>

      <div className="flex min-h-0 flex-1 flex-col gap-4 p-4 md:flex-row">

        <div className="relative isolate flex min-w-0 flex-1 flex-col items-center gap-3 md:min-h-[calc(100vh-93px)]">
          {/* 背景:延伸过的整间屋子,铺满这一栏;牌桌盒子正好落在原照片那一段上 */}
          <TableScene boxWidth={TABLE_BOX_WIDTH} />
          {/* 本手结算(0128 去掉牌桌聊天后):浮在这一栏左上角,桌子左边的空地上;牌亮完再出,× 可关 */}
          {boardDone && (
            <div className="absolute left-0 top-0 z-30">
              <HandResult onDismiss={clearResult} />
            </div>
          )}
          <div
            data-testid="table-box"
            className="relative isolate w-full mx-auto"
            style={{
              // 盒子就是(裁过的)照片,比例 TABLE_ASPECT;高度用满页头 + 操作区之外剩下的(≈ 220px),
              // 宽度不再封顶,大屏上桌子跟着变大(0127)
              width: TABLE_BOX_WIDTH,
              aspectRatio: TABLE_ASPECT.toFixed(4),
            }}
          >

            {/* 公共牌:桌心 5 个固定槽位。翻牌占 0–2 不再挪动,转牌/河牌依次补上;按上面的节奏一街一街亮。 */}
            {/* 一手没发公共牌就结束了(翻牌前弃牌),之后只是有人亮牌:不画空的五个牌槽 */}
            {tableCardsVisible && (gameStarted || state.board.length > 0 || state.rabbit !== null) && (
              <div
                data-testid={twice ? "second-board" : undefined}
                className="absolute left-1/2 top-1/2 z-10 flex -translate-x-1/2 -translate-y-1/2 items-center gap-2"
              >
                {[0, 1, 2, 3, 4].map((i) => {
                  const code = state.board[i] ? cardCode(state.board[i]) : ""
                  // 发两次:全下之后才发的那几张分成上下两半(上 = 第一次,下 = 第二次),和共用的牌左右对齐、上下对称
                  if (twice && i >= ritBase) {
                    return (
                      <div key={i} className="flex shrink-0 flex-col items-center gap-1.5">
                        <div data-run1-card className="relative h-16 w-12 rounded-[10px] border border-white/10 bg-black/15">
                          {i === ritBase && (
                            <span className="absolute -left-5 top-1/2 -translate-y-1/2 font-condensed text-sm font-bold text-amber-200">①</span>
                          )}
                          {communityCards[i] && i < shownBoard && (
                            <PokerCard
                              card={communityCards[i]}
                              size="md"
                              className={cn("deal-in h-full w-full", madeClass(best1?.has(code) ?? false))}
                            />
                          )}
                        </div>
                        <div data-run2-card className="relative h-16 w-12 rounded-[10px] border border-white/10 bg-black/15">
                          {i === ritBase && (
                            <span className="absolute -left-5 top-1/2 -translate-y-1/2 font-condensed text-sm font-bold text-amber-200">②</span>
                          )}
                          {secondCards[i] && shownSecond && (
                            <PokerCard
                              card={secondCards[i]}
                              size="md"
                              className={cn("deal-in h-full w-full", madeClass(best2?.has(cardCode(state.secondBoard[i])) ?? false))}
                            />
                          )}
                        </div>
                      </div>
                    )
                  }
                  return (
                    <div key={i} className="relative h-20 w-14 shrink-0 rounded-[10px] border border-white/10 bg-black/15" style={{ zIndex: 5 - i }}>
                      {communityCards[i] && i < shownBoard ? (
                        // 翻牌:三张一起落在第一张的位置,再向右滑开到各自的槽位;转牌/河牌单张落下
                        <PokerCard
                          card={communityCards[i]}
                          size="md"
                          className={cn(
                            "h-full w-full",
                            i < 3 ? "flop-slide" : "deal-in",
                            madeClass((best1?.has(code) ?? false) || (twice && (best2?.has(code) ?? false))),
                          )}
                          style={i < 3 ? ({ "--dx": `${-i * 64}px` } as React.CSSProperties) : undefined}
                        />
                      ) : !gameStarted && i >= state.board.length && rabbitCards[i - state.board.length] ? (
                        <div data-rabbit-card className="deal-in h-full w-full rounded-[10px] opacity-60 outline-2 outline-offset-2 outline-dashed outline-pink-300/80">
                          <PokerCard card={rabbitCards[i - state.board.length]} size="md" className="h-full w-full" />
                        </div>
                      ) : null}
                    </div>
                  )
                })}
              </div>
            )}

            {/* 全下后问「发两次吗」;问完了在底池位置标出结果 */}
            {state.rit && (
              <div className="absolute left-1/2 top-[24%] z-40 -translate-x-1/2 -translate-y-1/2">
                <RunItTwice rit={state.rit} me={state.me} />
              </div>
            )}
            {state.ritTwice === true && tableCardsVisible && (
              <div
                data-testid="rit-twice-badge"
                className="absolute left-1/2 top-[31%] z-10 -translate-x-1/2 rounded-full bg-amber-400 px-2.5 py-0.5 text-[11px] font-extrabold tracking-wide text-black shadow"
              >
                RUN IT TWICE
              </div>
            )}

            <TableNotices state={state} />
            {/* 输光了:补筹码 / 观战 / 离开(不选就自动观战) */}
            {me && me.points === 0 && state.bustPrompt && bustReady && (
              <BustedPrompt state={state} seat={me.seat_position} onLeave={handleLeave} />
            )}
            {/* 管理员:待批的加筹码申请,收到钱就批准 */}
            {state.isAdmin && <ChipRequests state={state} />}

            {/*
              底池:放在公共牌上方、桌子正中,筹码堆 + 数额。只渲染服务器给的数,不本地累加
              (累加就会和服务器分叉,见 docs/architecture.md 不变量 1)。
            */}
            {gameStarted && (
              <div
                className="absolute z-10 flex -translate-x-1/2 -translate-y-1/2 flex-col items-center gap-1"
                style={{ left: `${POT_SPOT.left}%`, top: `${POT_SPOT.top}%` }}
              >
                {pot > 0 && <ChipStack amount={pot} label={false} maxCols={6} />}
                <div className="rounded-full border border-amber-500/40 bg-black/70 px-2 py-px text-[11px] font-semibold leading-[18px] text-amber-200 shadow">
                  Pot <span data-testid="pot-amount" className="num text-xs">{formatChips(pot)}</span>
                </div>
              </div>
            )}

            {/*
              结算展示期的标签,占底池的位置。没有它,留在桌上的牌与「正在打的一手」在视觉上分不开。
            */}
            {tableCardsVisible && !gameStarted && (
              <div
                className="absolute z-10 -translate-x-1/2 -translate-y-1/2 rounded-full border border-emerald-500/40 bg-black/70 px-3 py-1 text-xs font-semibold text-emerald-200"
                style={{ left: `${POT_SPOT.left}%`, top: `${POT_SPOT.top}%` }}
                data-testid="showdown-recap"
              >
                {state.reveals.length > 0
                  ? "上一手摊牌"
                  : state.rabbit
                    ? `剩余公共牌 · ${state.rabbit.by} 看的`
                    : anyShown
                      ? "上一手亮牌"
                      : "上一手"}
              </div>
            )}

            {/* 本街各家的下注:从座位滑到身前的下注线上,筹码堆的高矮/颜色随金额变 */}
            {gameStarted &&
              state.players
                .filter((p) => p.bet_amount > 0)
                .map((p) => (
                  <FlyingChips
                    key={`bet-${state.handStatus}-${p.nickname}`}
                    from={spotOf(p.seat_position + 1)}
                    to={betSpotOf(p.seat_position + 1)}
                    amount={p.bet_amount}
                    tag={blindTag(p)}
                  />
                ))}

            {/* 换街收进底池 / 结算派给赢家 */}
            {/* 发牌:牌背一张张飞到每个人面前 */}
            {deal &&
              [...deal.seats, ...deal.seats].map((seatPos, k) => (
                <FlyingCard
                  key={`${deal.id}-${k}`}
                  from={DEAL_FROM}
                  to={dealTarget(seatPos)}
                  delay={k * DEAL_GAP}
                  duration={DEAL_DUR}
                  card={backPair[0]}
                />
              ))}

            {flights.map((f) => (
              <FlyingChips key={f.id} from={f.from} to={f.to} amount={f.amount} label={false} delay={f.delay} duration={550} fadeOut />
            ))}

            {/* Player info cards - MANUAL POSITIONING */}
            {/* Each card position is set manually using percentages (0-100%) */}
            {/* left: 0% = far left, 50% = center, 100% = far right */}
            {/* top: 0% = top, 50% = center, 100% = bottom */}
            {seats.map((seat) => {
              // Seat positions: bottom row (5,6,7) aligned at same top; user (6) centered
              // 座位点位与大厅预览共用一份(见 components/tableSeats.ts),对准底图上画的 9 把椅子。
              // 画在哪把椅子上:按视角旋转过(自己永远在正下方),见上面的 spotOf。
              const position = spotOf(seat.number)

              // 空座要能点:观战者靠它入座(sit_down)。原 mock 版直接不渲染空座,
              // 于是进房后根本没有入座的入口——0079 的浏览器测试才发现这条死路。
              if (!seat.player) {
                return (
                  <button
                    key={seat.number}
                    type="button"
                    data-empty-seat={seat.number}
                    onClick={() => handleSeatClick(seat.number)}
                    disabled={!!me}
                    title={me ? "你已入座" : `坐到 ${seat.number} 号位`}
                    className="absolute -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-dashed border-primary/50 bg-black/40 px-3 py-2 text-xs text-primary/80 hover:bg-primary/20 disabled:opacity-30 disabled:hover:bg-black/40"
                    style={{ left: `${position.left}%`, top: `${position.top}%` }}
                  >
                    入座 {seat.number}
                  </button>
                )
              }

              // 只有自己的座位(以及摊牌后被亮牌的人)取得到牌,别人一律取不到——这正是隐私边界。
              // 所以必须兜 []:原 mock 给所有座位都发了牌,直接读 .length 不会崩,换成真实数据后
              // 其余座位是 undefined,页面会整个白屏(0080 由浏览器测试发现)。
              const isCurrent = seat.player.id === "current"
              // 这个座位上的人被摊牌亮过牌没有。只用在**别人**的座位上:自己的牌本来就朝上,
              // 该不该扣着由「我弃没弃牌」决定,与摊牌无关(自己也在 reveals 里,但那不是判据)。
              // 摊牌亮出的牌也等公共牌亮完再翻
              const revealedEntry = boardDone ? revealedHands.get(seat.player.name) : undefined
              const revealed = revealedEntry?.cards
              const isRevealed = revealed !== undefined
              // 自己的座位取自己的底牌,别人的座位只可能取到摊牌亮出来的那份。
              // 别人:摊牌亮了就画亮出来的;否则手牌进行中、他在这手里,就画两张牌背(GG 那样)
              const dealtIn = gameStarted && state.players.some((p) => p.nickname === seat.player!.name)
              const hand =
                (tableCardsVisible ? (isCurrent ? myHand : (revealed ?? (dealtIn ? backPair : null))) : null) ?? []
              /** 发牌动画还没飞到的那张先不画 */
              const dealHide = (k: number) => (cardLanded(seat.number - 1, k) ? "" : "invisible")
              const lastAction = state.lastActions[seat.player.name]
              const made = showMadeHands ? madeHands.get(seat.player.name) : undefined
              // 这个座位两张底牌的协议形(比对「用没用到」):自己取私发的底牌,别人取摊牌亮出的那份
              const holeWire = isCurrent ? state.yourHoleCards : state.reveals.find((r) => r.nickname === seat.player!.name)?.hole_cards
              const holeClass = (k: number) =>
                made && holeWire ? madeClass(made.best.has(cardCode(holeWire[k])) || made.best2.has(cardCode(holeWire[k]))) : ""
              const madeLabel = made && (
                <span
                  data-hand-name={made.name}
                  className={cn(
                    "deal-in z-30 whitespace-nowrap rounded-md px-2 py-0.5 text-[11px] font-bold shadow-lg ring-1",
                    isBoardWinner(seat.player.name)
                      ? "bg-gradient-to-b from-amber-300 to-amber-500 text-black ring-amber-200"
                      : "bg-black/80 text-slate-100 ring-white/15",
                  )}
                >
                  {isBoardWinner(seat.player.name) && "★ "}
                  {made.name2 ? (
                    <>
                      <span className="opacity-70">①</span> {zhHandName(made.name)} <span className="opacity-70">②</span>{" "}
                      {zhHandName(made.name2)}
                    </>
                  ) : (
                    zhHandName(made.name)
                  )}
                </span>
              )
              const seatFolded =
                tableCardsVisible && state.players.find((p) => p.nickname === seat.player!.name)?.status === "folded"

              return (
                <div
                  key={seat.number}
                  // 测试钩子:座位号 + 该座位当前筹码(服务器给的值)。按文案定位太脆——改一句提示
                  // 就能弄坏用例,而「这个座位上还剩多少」是免盲/买入/结算都要断言的东西。
                  data-seat={seat.number}
                  data-seat-points={seat.player.points ?? ""}
                  className={cn(
                    "absolute flex flex-col items-center",
                    !isCurrent && "gap-0.5"
                  )}
                  style={{
                    left: `${position.left}%`,
                    top: `${position.top}%`,
                    transform: "translate(-50%, -50%)",
                    zIndex: 20,
                    minWidth: isCurrent ? "120px" : "100px",
                  }}
                >
                  {/* 表情(0126):弹在座位上方;屏蔽了就只看自己的 */}
                  <SeatMeme
                    emote={hideMemes && seat.player.name !== state.me ? undefined : state.emotes[seat.player.name]}
                  />
                  {/* 欠一个入局盲:标出来,否则「为什么他没被发牌」在界面上无从解释(值由服务器给) */}
                  {seat.owesEntry && (
                    <span
                      data-owes-entry={seat.number}
                      title="下一手需付一个大盲才能入局(或等大盲位轮到他),见免盲投票"
                      className="absolute -top-3 z-30 rounded-full border border-amber-500/60 bg-black/80 px-1.5 py-0.5 text-[10px] leading-none text-amber-300"
                    >
                      等入局
                    </span>
                  )}
                  {/* 这一街最近的动作:Check / Call / Raise / Fold,像真牌桌那样挂在座位旁 */}
                  {/* 弃牌的人不挂气泡:变灰的信息条已经说明了 */}
                  {gameStarted && lastAction && lastAction.kind !== "fold" && (
                    <span
                      key={`${lastAction.kind}-${lastAction.amount}`}
                      data-action-bubble={lastAction.kind}
                      className={cn(
                        "deal-in absolute left-full top-1/2 z-30 ml-1 -translate-y-1/2 whitespace-nowrap rounded-md px-2 py-0.5 text-xs font-bold shadow-lg",
                        actionBubble(lastAction).cls,
                      )}
                    >
                      {actionBubble(lastAction).text}
                    </span>
                  )}
                  {isCurrent ? (
                    <>
                      {/* Current player: cards on top, half covered by info bar. Folded: no cards at all, just
                          the grey bar (the slot keeps its size so the bar doesn't jump). */}
                      {madeLabel && <div className="absolute -top-9 left-1/2 -translate-x-1/2">{madeLabel}</div>}
                      {tableCardsVisible && hand.length === 2 && (
                        <div
                          data-my-cards-folded={currentPlayerFolded || undefined}
                          className={cn("relative z-0 flex justify-center -mb-10", currentPlayerFolded && "opacity-45 grayscale")}
                        >
                          <div className="flex items-end min-h-[32px]">
                            <PokerCard card={hand[0]} size="lg" className={cn("origin-bottom -mr-6 -rotate-[10deg]", holeClass(0), dealHide(0))} />
                            <PokerCard card={hand[1]} size="lg" className={cn("origin-bottom -ml-6 rotate-[10deg]", holeClass(1), dealHide(1))} />
                          </div>
                        </div>
                      )}
                      <div className="relative z-10">
                        {/* 「Folded」只在有牌可谈的时候才成立:进行中的手牌,或结算展示期。
                            state.players 不随 hand_ended 清空,所以不加闸门的话,弃过牌的人会在
                            两手之间一直挂着这个标(以及下面那层变暗),而那时他并不在任何一手里。 */}
                        <PlayerInfoCard
                          player={seat.player}
                          isButton={seat.isButton}
                          isCurrentPlayer={true}
                          folded={tableCardsVisible && currentPlayerFolded}
                          position={positions.get(seat.number - 1)}
                          className="scale-105"
                        />
                      </div>
                    </>
                  ) : (
                    <>
                      <PlayerInfoCard
                        player={seat.player}
                        isButton={seat.isButton}
                        isCurrentPlayer={false}
                        folded={seatFolded}
                        position={positions.get(seat.number - 1)}
                        className="scale-90"
                      />
                      {tableCardsVisible && (!seatFolded || isRevealed) && hand.length === 2 && (
                        // 摊牌亮出来的人才朝上。这里曾硬写 isHidden,所以亮牌事件收到了、也投影进来了,
                        // 渲染出来还是牌背 —— 而 BACKEND_GUIDE §5 的口径是「摊牌才翻」。
                        // `isHidden` 今天恒为 false(取不到牌就根本不渲染),写成条件式是因为判据在这里:
                        // 朝上与否取决于**服务器发没发这张牌**。局中给对手画牌背还没做,见 TODO 0105·A。
                        // 摊牌亮出来的牌用小号(sm),紧贴在信息条下面,名称再贴在牌下:大号会压到桌沿和别的座位
                        // 底下一排(0127):牌画在名牌上面(朝桌心),不往下伸进操作区
                        <div className={cn("flex items-center gap-1", cardsAbove(position) ? "order-first -mb-1 flex-col-reverse" : "-mt-1 flex-col")}>
                          <div className="flex gap-0.5">
                            <PokerCard card={hand[0]} isHidden={!isRevealed || !!revealedEntry?.hidden[0]} size="sm" className={cn("rounded-md", holeClass(0), dealHide(0))} />
                            <PokerCard card={hand[1]} isHidden={!isRevealed || !!revealedEntry?.hidden[1]} size="sm" className={cn("rounded-md", holeClass(1), dealHide(1))} />
                          </div>
                          {madeLabel}
                        </div>
                      )}
                    </>
                  )}
                  {/* 行动倒计时:挂在正在行动的人下面(到点由服务器替他过牌或弃牌) */}
                  {gameStarted && boardDone && acting?.nickname === seat.player.name && state.turnStartedAt !== null && (
                    <div className={cn("absolute left-1/2 z-30 w-[110px] -translate-x-1/2", isCurrent || cardsAbove(position) ? "-bottom-3" : "top-[46px]")}>
                      <TurnClock startedAt={state.turnStartedAt} total={state.actionTimeout} />
                    </div>
                  )}
                </div>
              )
            })}

          </div>

          {/*
            ── 牌桌下方的操作区:行动按钮居中(正对自己的座位);入座/买入/准备/自动下一手放在左边。
            没有行动区的时候(两手之间、弃了牌)这些控件本身居中。都不压在桌面上。 ──
          */}
          <div
            className={cn(
              "w-full max-w-[1300px] gap-3",
              showActions ? "flex flex-col items-center lg:grid lg:grid-cols-[1fr_auto_1fr] lg:items-end" : "flex justify-center",
            )}
          >
            <div className={cn("flex flex-wrap items-center gap-2", showActions && "lg:justify-self-start")}>
              {!me && (
                <p className="rounded-lg border border-line bg-panel/90 px-3 py-2 text-sm text-muted-ink">
                  观战中 · 点桌上空位入座
                </p>
              )}

              {/* 已入座但桌上没筹码:必须先买入才能准备(buy_in)。 */}
              {me && me.points === 0 && (
                <div className="panel flex items-center gap-2 p-2">
                  <input
                    type="number"
                    aria-label="买入额"
                    min={state.buyInMin}
                    max={state.buyInMax}
                    step={state.bigBlind || 1}
                    value={buyInAmount || state.buyIn}
                    onChange={(e) => setBuyInAmount(Number(e.target.value))}
                    className="num h-10 w-28 rounded-lg border border-line bg-room px-3 text-lg font-semibold text-ink focus:border-gold focus:outline-none"
                  />
                  <button
                    type="button"
                    onClick={handleBuyIn}
                    disabled={!buyInOk}
                    className="h-10 rounded-lg bg-gold px-5 font-condensed text-lg font-semibold text-[#1a1405] hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    买入
                  </button>
                  {/* 买入限制(0128):服务器也会拒,这里先说清楚 */}
                  <span data-testid="buy-in-range" className={cn("text-xs", buyInOk ? "text-muted-ink" : "text-[#ff9aa2]")}>
                    {state.buyInMin.toLocaleString()}–{state.buyInMax.toLocaleString()}
                  </span>
                </div>
              )}

              {/* 没筹码了:直接在这里申请(在别处付款,管理员批准后上桌) */}
              {me && me.points === 0 && !state.chipRequests.some((r) => r.nickname === state.me) && (
                <RequestChips state={state} prominent />
              )}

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
              {!gameStarted && state.nextHand && <NextHandBar nextHand={state.nextHand} me={state.me} />}

              {/* 表情(0126):坐着才能发 */}
              {me && <MemePicker onHiddenChange={setHideMemes} />}

              {/* 暂离:之后的手不发我牌,倒计时也不等我 */}
              {me && (
                <button
                  type="button"
                  data-testid="sit-out-toggle"
                  onClick={() => setSittingOut(!sittingOut, me.seat_position)}
                  title={sittingOut ? "回来接着打" : "暂离:之后的手先不发我牌"}
                  className={cn(
                    "h-10 rounded-lg border px-3 text-xs font-semibold",
                    sittingOut ? "border-amber-400/60 bg-amber-500/15 text-amber-200" : "border-line bg-panel/80 text-muted-foreground hover:text-ink",
                  )}
                >
                  {sittingOut ? "回来" : "暂离"}
                </button>
              )}

              {me && !gameStarted && !state.nextHand && !sittingOut && (
                <>
                  {!isReady ? (
                    <button
                      type="button"
                      onClick={() => setReady(true, me.seat_position)}
                      disabled={me.points === 0}
                      className="h-12 rounded-xl bg-call px-8 font-condensed text-xl font-semibold text-white shadow-[0_10px_20px_-10px_rgba(0,0,0,0.9)] hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-35"
                    >
                      Ready
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={() => setReady(false, me.seat_position)}
                      title="取消准备"
                      className="h-12 rounded-xl border border-call/60 bg-call/15 px-5 font-condensed text-lg font-semibold text-call"
                    >
                      ✓ 已准备
                    </button>
                  )}
                  {isReady && readyPlayers < 2 && (
                    <span className="text-sm text-muted-foreground">
                      至少要 2 个准备好的玩家才能开局{process.env.NODE_ENV === "development" ? "。点右上角「AI 对手」加几个?" : "。"}
                    </span>
                  )}
                  {allReady && (
                    <button
                      type="button"
                      onClick={() => startHand(me.seat_position)}
                      className="h-12 rounded-xl bg-gold px-8 font-condensed text-xl font-semibold text-[#1a1405] shadow-[0_10px_20px_-10px_rgba(0,0,0,0.9)] hover:brightness-110"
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
                turnKey={turnKey}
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
                onFold={ifMyTurn(fold)}
                onCheck={ifMyTurn(check)}
                // 筹码不够跟满:跟注就是全下(目标额 = 自己能到的最高额),不然服务器会拒「超过可用」
                onCall={ifMyTurn(() => bet(Math.min(state.lastBet, mine.points + mine.bet_amount)))}
                // 留空就按服务器给的下限 min_raise_to,不用前端自编的式子(BUG-19)。
                onRaise={(to) => canAct && mine && bet(to || state.minRaiseTo)}
                onAllIn={ifMyTurn(() => bet(mine.points + mine.bet_amount))}
              />
            )}
            {/* grid 右栏占位,让中间一栏真正居中 */}
            {showActions && <div className="hidden lg:block" />}
          </div>
        </div>
      </div>

      <ConnectionBanner />
      <FreeEntryVote />
    </div>
  )
}

export default function GamePage() {
  return (
    <Suspense fallback={<div className="min-h-screen bg-background" />}>
      <GameView />
    </Suspense>
  )
}
