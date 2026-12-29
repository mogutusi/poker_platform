import { useEffect, useState } from "react"
import type { RoomState } from "@/store/room"

export function useBoardReveal(state: RoomState) {
  /**
   * 发公共牌的节奏,像真牌桌:翻牌一次三张,停一下再转牌,再停一下河牌。服务器在全下跑牌时会
   * 一次给齐 5 张,这里也照样一街一街地亮。只是**延后显示**服务器已经给的牌,不改内容。
   * 牌没亮完之前:不给行动按钮、不亮对手底牌、不弹结算,免得画面跑到牌前面。
   */
  const [shownBoard, setShownBoard] = useState(state.board.length)
  useEffect(() => {
    const len = state.board.length
    if (state.boardFromSnapshot || len < shownBoard) {
      setShownBoard(len) // 新一手 / 快照:直接对齐
      return
    }
    if (len === shownBoard) return
    const next = shownBoard < 3 ? 3 : shownBoard + 1
    const t = setTimeout(() => setShownBoard(Math.min(next, len)), shownBoard === 0 ? 650 : 1000)
    return () => clearTimeout(t)
  }, [state.board.length, state.boardFromSnapshot, shownBoard])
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
  const communityDone = firstDone && (state.secondBoard.length === 0 || shownSecond)
  // 普通摊牌先翻服务器指定的两张，再一起显示其他公开牌和结算。
  // 用本次摊牌数组区分手牌，连续两手同一人先亮也不会跳过等待。
  const staged = communityDone && !state.secondBoard.length && state.firstToShow && state.reveals.length > 1
    ? state.reveals : null
  const [finished, setFinished] = useState<RoomState["reveals"] | null>(null)
  useEffect(() => {
    if (!staged) {
      setFinished(null)
      return
    }
    const timer = setTimeout(() => setFinished(staged), 400)
    return () => clearTimeout(timer)
  }, [staged])
  const showingFirst = staged !== null && finished !== staged
  const boardDone = communityDone && !showingFirst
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
  return { shownBoard, shownSecond, boardDone, showingFirst, bustReady }
}
