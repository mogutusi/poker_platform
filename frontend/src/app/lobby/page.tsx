"use client"

import { useEffect, useMemo, useState } from "react"
import { useRouter } from "next/navigation"
import {
  fetchLeaderboardStats,
  fetchProfile,
  fetchRooms,
  logout,
  type PublicStatsEntry,
  type RoomMeta,
} from "@/transport/rest"
import { getSession, endSession } from "@/transport/session"
import type { Withdrawal } from "@/transport/wallet"
import { TABLE_ROOM, roomLabel } from "@/transport/config"
import { connectLobby, endLocalState } from "@/store/actions"
import { clearRequestResult, retainedSeat, setMe } from "@/store/room"
import { useRoom } from "@/store/useRoom"
import { loadChipRequests } from "@/store/actions"
import RequestChips from "@/components/RequestChips"
import ChipLedger from "@/components/admin/ChipLedger"
import ChipRequests from "@/components/admin/ChipRequests"
import Avatar from "@/components/Avatar"
import PlayerInfoCard from "@/components/PlayerInfoCard"
import { TABLE_ASPECT, TABLE_SEAT_SPOTS } from "@/components/tableSeats"
import ConnectionBanner from "@/components/ConnectionBanner"
import AppNav from "@/components/AppNav"
import { cn } from "@/lib/utils"
import { MAX_TABLE_SEATS } from "@/utils/positions"
import TablePhoto from "@/components/table/TablePhoto"
import styles from "./preview.module.css"

/** 大厅只给摘要,详情在「排行榜」页签,所以只取前几名。 */
const LEADERBOARD_PREVIEW = 5
/** 房间列表刷新间隔。大厅还没有实时推送(lobby.md:LobbyBroadcast 未做),靠轮询让桌上的人与筹码跟上。 */
const ROOMS_POLL_MS = 4000

const ROOM_STATUS_TEXT: Record<RoomMeta["status"], string> = {
  pending_start: "等待开局",
  hand_started: "牌局进行中",
}

/**
 * 大厅。主角就是那张桌子:和牌桌页同一张照片、同一套座位点位(components/tableSeats.ts),
 * 坐着的是真实的人(房间列表带的公开信息),房名印在台呢中间。点空位 = 进房并坐到那个位置。
 * 旁边只有两样安静的东西:自己的积分,和牌桌净盈亏前几名。
 */
export default function LobbyPage() {
  const router = useRouter()
  const [playerName, setPlayerName] = useState<string>("")
  const [points, setPoints] = useState<number | null>(null)
  const [joiningSeat, setJoiningSeat] = useState<number | null>(null)

  const [leaderboard, setLeaderboard] = useState<PublicStatsEntry[] | null>(null)
  const [boardProgress, setBoardProgress] = useState<number | null>(null)
  const [boardError, setBoardError] = useState(false)
  const [rooms, setRooms] = useState<RoomMeta[]>([])
  const [loadError, setLoadError] = useState<string | null>(null)
  const [loginNotice, setLoginNotice] = useState("")
  // 筹码申请仅限已离房的玩家，待批和发放中不能进房。
  const roomState = useRoom()
  const retained = retainedSeat(roomState)
  const live = roomState.operationMode === "live"
  const [withdrawal, setWithdrawal] = useState<Withdrawal | null | undefined>(undefined)
  const [capacity, setCapacity] = useState(0)
  const [walletError, setWalletError] = useState(false)
  const mine = roomState.chipRequests.some((row) => row.nickname === roomState.me)
  const grantActive = live && (mine || roomState.grantIssuing)
  const entryBlocked = !!retained || withdrawal !== null || grantActive || walletError
  useEffect(() => {
    if (!roomState.me) return
    let cancelled = false
    const load = () => void loadChipRequests(roomState.isAdmin)
      .then((data) => {
        if (cancelled) return
        setWithdrawal(data.withdrawal)
        setCapacity(data.grant_capacity)
        setWalletError(false)
      })
      .catch(() => { if (!cancelled) setWalletError(true) })
    load()
    const t = setInterval(load, 20_000)
    return () => {
      cancelled = true
      clearInterval(t)
    }
  }, [roomState.me, roomState.isAdmin, roomState.myRequestResult])
  // 到账推送只在数据库事务完成后发送，重新拉取账户余额。
  const result = roomState.myRequestResult
  useEffect(() => {
    if (!result) return
    const refresh = () =>
      void fetchProfile()
        .then((p) => setPoints(p.points))
        .catch(() => undefined)
    const t1 = setTimeout(refresh, 1500)
    const t2 = setTimeout(refresh, 4000)
    const t3 = setTimeout(clearRequestResult, 8000)
    return () => [t1, t2, t3].forEach(clearTimeout)
  }, [result])

  /** 只开一张桌(0116):就是 TABLE_ROOM。还没人进过时后端还没建房,画一张空桌,进去就建。 */
  const room = rooms.find((r) => r.id === TABLE_ROOM) ?? null

  /** 桌上的座位:谁坐哪、桌上多少筹码,都取自房间列表。还没有房间时画一张 9 座的空桌。 */
  const seats = useMemo(() => {
    const total = Math.min(room?.max_seats ?? MAX_TABLE_SEATS, MAX_TABLE_SEATS)
    return Array.from({ length: total }, (_, i) => {
      const taken = room?.seats?.find((s) => s.seat_position === i)
      return { number: i + 1, player: taken ? { id: taken.nickname, name: taken.nickname, points: taken.points } : undefined }
    })
  }, [room])

  useEffect(() => {
    // 会话只活在内存里(见 docs/transport.md §六),刷新页面就没了,回登录页重登。
    const session = getSession()
    if (!session) {
      router.replace("/")
      return
    }
    setLoginNotice([
      session.rotateHint && "本次登录使用的是旧密钥，请尽快向管理员领取新密钥，在下次登录时更换。",
      session.deviceWarning,
    ].filter(Boolean).join(" "))
    let cancelled = false

    // 大厅也挂着 ws:账号在别处登录 / 会话失效时大厅也能及时退回登录页。
    // 不在离开大厅时断开——去牌桌那一跳要接着用这条连接(见 transport/ws.ts 的复用)。
    connectLobby((reason) => router.replace(`/?reason=${reason}`))

    // 牌局统计可能正在回填，不让排行榜拖住桌面预览和账户余额。
    fetchRooms()
      .then((roomList) => !cancelled && setRooms(roomList))
      .catch(() => !cancelled && setLoadError("读取大厅数据失败，请稍后再试。"))
    fetchLeaderboardStats({ period: "all", metric: "net", order: "desc", limit: LEADERBOARD_PREVIEW }, percent => {
      if (!cancelled) setBoardProgress(percent)
      return !cancelled
    })
      .then(({ entries }) => !cancelled && setLeaderboard(entries))
      .catch(() => !cancelled && setBoardError(true))
    // 之后只轮询房间列表,让桌上的人与筹码跟着变。失败就等下一轮,不覆盖上面的报错。
    const poll = setInterval(() => {
      fetchRooms()
        .then((roomList) => !cancelled && setRooms(roomList))
        .catch(() => undefined)
    }, ROOMS_POLL_MS)

    fetchProfile()
      .then((profile) => {
        if (cancelled) return
        setPlayerName(profile.nickname)
        setPoints(profile.points)
        // 牌桌用 me 判断哪个座位属于当前玩家。
        setMe(profile.nickname, profile.is_admin ?? false, profile.operation_mode ?? "live")
      })
      .catch(() => {
        /* 摘要缺失比整页报错好:积分卡显示占位。 */
      })

    return () => {
      cancelled = true
      clearInterval(poll)
    }
  }, [router])


  /** 点空座 = 进房并直接坐到这个座位(牌桌页读 ?seat=);点有人的座位就只是进房观战。 */
  const handleSeatClick = (seatNumber: number) => {
    if (entryBlocked) return
    setJoiningSeat(seatNumber)
    const taken = room?.seats?.some((s) => s.seat_position === seatNumber - 1)
    router.push(`/game?room=${encodeURIComponent(TABLE_ROOM)}${taken ? "" : `&seat=${seatNumber}`}`)
  }

  const handleLogout = () => {
    // 先告诉服务器吊销这个会话,再清本地(0097 / BUG-8)。best-effort:吊销失败也照样退出。
    // **顺序是必须的**:logout() 同步地读会话、封好帧,之后才 await fetch,所以必须排在 endSession() 之前。
    void logout().catch(() => undefined)
    endLocalState()
    endSession()
    router.replace("/")
  }

  const me = playerName

  return (
    <div className="relative min-h-screen overflow-hidden bg-background p-2.5 text-foreground sm:p-4 md:p-8">
      {/* 背景花色,与登录页同一套 */}
      <div className="pointer-events-none absolute inset-0 opacity-10">
        <div className="float absolute -top-4 left-10 text-8xl md:text-9xl">♠</div>
        <div className="float absolute right-10 top-20 text-7xl md:text-8xl" style={{ animationDelay: "0.5s" }}>
          ♥
        </div>
        <div className="float absolute bottom-24 left-6 text-7xl md:text-8xl" style={{ animationDelay: "1s" }}>
          ♣
        </div>
        <div className="float absolute -bottom-4 right-6 text-8xl md:text-9xl" style={{ animationDelay: "1.5s" }}>
          ♦
        </div>
      </div>

      <AppNav className="relative z-20 mx-auto mb-3 max-w-7xl max-sm:px-1 max-sm:py-1 sm:mb-6" />
      {retained && (
        <section role={retained.activeHand ? "alert" : "status"} data-testid="retained-seat"
          className={cn("relative mx-auto mb-4 flex max-w-7xl flex-wrap items-center justify-between gap-3 rounded-xl border-2 p-4",
            retained.activeHand ? "border-orange-400 bg-orange-950 text-orange-100" : "border-primary/50 bg-card text-primary")}>
          <div>
            <p className="font-semibold">{retained.activeHand ? "本手仍在进行，请立即返回原牌桌" : "已为你保留座位"}</p>
            <p className="text-sm">{roomLabel(retained.room)} · {retained.number} 号位
              {retained.sittingOut && " · 当前已暂离，回桌后点击“回来”才会参加后续牌局。"}
            </p>
          </div>
          <button type="button" data-testid="return-to-table"
            onClick={() => router.push(`/game?room=${encodeURIComponent(retained.room)}`)}
            className="rounded-lg bg-primary px-5 py-3 font-bold text-primary-foreground">返回原牌桌</button>
        </section>
      )}
      {loginNotice && (
        <p role="status" className="relative mx-auto mb-4 max-w-7xl rounded-lg border border-amber-500/40 bg-amber-950/80 p-3 text-sm text-amber-100">
          {loginNotice}
        </p>
      )}

      <div className="relative z-10 mx-auto grid max-w-7xl grid-cols-1 gap-3 sm:gap-6 lg:grid-cols-[minmax(0,1fr)_300px]">
        {/* ── 桌子 ── */}
        <section aria-label="牌桌" className="flex min-w-0 flex-col gap-2 sm:gap-3">
          {/* 桌况:一行,全部取自 RoomMeta */}
          <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-2">
            <h1 className="font-condensed text-2xl font-semibold leading-none text-primary sm:text-4xl">
              {roomLabel(room ? room.id : TABLE_ROOM)}
            </h1>
            {room && (
              <dl className="flex flex-wrap gap-x-3 gap-y-1 text-xs sm:gap-x-5 sm:text-sm">
                <Fact label="盲注" value={`${room.small_blind}/${room.big_blind}`} />
                <Fact label="买入" value={room.buy_in.toLocaleString()} />
                <Fact label="在座" value={`${room.seated}/${seats.length}`} />
                <Fact label="观战" value={String(room.watching)} />
                <div className="flex items-center">
                  <span
                    className={cn(
                      "rounded-full px-2.5 py-0.5 text-xs font-semibold",
                      room.status === "hand_started" ? "bg-emerald-500/15 text-emerald-300" : "bg-white/5 text-muted-foreground",
                    )}
                  >
                    {ROOM_STATUS_TEXT[room.status]}
                  </span>
                </div>
              </dl>
            )}
          </div>

          {/* 宽屏对齐桌面照片。窄屏按相同座次围成网格，为中间的桌标留出独立区域。 */}
          <div className={cn(styles.preview, "relative isolate w-full")} style={{ aspectRatio: TABLE_ASPECT.toFixed(4), containerType: "inline-size" }}>
            {/* 和牌桌页同一张裁过的照片 + 渐隐边(0127),座位点位才对得上 */}
            <TablePhoto dim={0.22} sizes="(min-width: 1024px) 900px, 100vw" />

            {/* 房名印在台呢中间,像牌室的桌标 */}
            <div className={cn(styles.stamp, "pointer-events-none flex flex-col items-center text-center sm:absolute sm:left-1/2 sm:top-[47%] sm:-translate-x-1/2 sm:-translate-y-1/2")}>
              {room ? (
                <>
                  {/* 字号跟着桌子宽度和房名长短走,长名字也保持一行、不出台呢 */}
                  <span
                    className="whitespace-nowrap font-condensed font-bold leading-none tracking-wide text-[#f3d98b]/90 sm:text-[#f3d98b]/25"
                    style={{ fontSize: `min(var(--lobby-stamp-size, 5rem), ${Math.min(11, 70 / Math.max(1, roomLabel(room.id).length))}cqw)` }}
                  >
                    {roomLabel(room.id)}
                  </span>
                  <span className="mt-1.5 whitespace-nowrap text-[10px] text-[#f3d98b]/80 sm:text-[min(0.875rem,1.6cqw)] sm:tracking-[0.3em] sm:text-[#f3d98b]/35">
                    无限注德州扑克
                  </span>
                </>
              ) : (
                <>
                  <span className="font-condensed text-sm font-semibold text-[#f3d98b]/90 sm:text-4xl sm:text-[#f3d98b]/70">桌上还没人</span>
                  <span className="mt-1 text-xs text-[#f3d98b]/80 sm:text-sm sm:text-[#f3d98b]/60">点空位坐下</span>
                </>
              )}
            </div>

            {seats.map((seat) => {
              const spot = TABLE_SEAT_SPOTS[seat.number] ?? { left: 50, top: 50 }
              return (
                <div
                  key={seat.number}
                  className={cn(styles[`seat${seat.number}`], "flex min-w-0 justify-center max-sm:z-10 max-sm:w-full max-sm:max-w-32 sm:absolute sm:-translate-x-1/2 sm:-translate-y-1/2")}
                  style={{ left: `${spot.left}%`, top: `${spot.top}%` }}
                >
                  {seat.player ? (
                    <button
                      type="button"
                      disabled={entryBlocked}
                      onClick={() => handleSeatClick(seat.number)}
                      title={`进房观战(${seat.player.name} 在 ${seat.number} 号位)`}
                      className="block min-w-0 rounded-lg focus-visible:outline-2 focus-visible:outline-primary max-sm:w-full"
                    >
                      <PlayerInfoCard
                        player={seat.player}
                        isCurrentPlayer={seat.player.name === me}
                        className={cn(styles.player, seat.player.points >= 1_000_000 && styles.largeStack, "pointer-events-none sm:scale-90")}
                      />
                    </button>
                  ) : (
                    <button
                      type="button"
                      data-lobby-seat={seat.number}
                      // 桌子还没建(重启后还没人进过)也能点:进房时后端就地建桌并让你坐下
                      disabled={joiningSeat !== null || entryBlocked}
                      onClick={() => handleSeatClick(seat.number)}
                      title={`坐到 ${seat.number} 号位`}
                      className={cn(
                        "flex h-14 w-16 flex-col items-center justify-center rounded-full border-2 border-dashed text-xs font-semibold leading-tight transition-colors sm:w-14",
                        "border-[#f3d98b]/45 bg-black/45 text-[#f3d98b]/80 enabled:hover:border-[#f3d98b] enabled:hover:bg-[#f3d98b]/15 enabled:hover:text-[#f3d98b]",
                        "disabled:cursor-not-allowed disabled:opacity-35",
                        joiningSeat === seat.number && "animate-pulse border-solid",
                      )}
                    >
                      {joiningSeat === seat.number ? "入座中" : "坐下"}
                      <span className="num text-[10px] font-normal opacity-70">{seat.number}</span>
                    </button>
                  )}
                </div>
              )
            })}
          </div>

          {/* 只开一张桌(0116);0120 起没有「进入牌桌」按钮:点空位直接坐下,点有人的座位进去观战 */}
          {withdrawal ? (
            <button onClick={() => router.push("/wallet")} className="rounded-xl border border-amber-400/40 bg-amber-400/10 p-3 text-left text-sm text-amber-100">
              提现 {withdrawal.amount.toLocaleString()} 积分，{withdrawal.status === "paid" ? "待你确认到账" : "等待管理员付款"}。
              提现期间暂停入桌{live && "和加码"}。前往钱包查看 →
            </button>
          ) : grantActive ? (
            <p className="text-sm text-amber-200">
              {mine ? "筹码申请待批，撤回或处理完成后可入房。" : "筹码发放中，到账后可入房。"}
            </p>
          ) : !retained && <p className="text-sm text-muted-foreground">点空位直接坐下,点有人的座位进去观战。</p>}

          {loadError && (
            <p role="alert" className="rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive">
              {loadError}
            </p>
          )}
          {walletError && (
            <p role="alert" className="text-sm text-amber-200">暂时无法更新账户状态，请到钱包查看进度。</p>
          )}
        </section>

        {/* ── 侧栏:我的积分 + 牌桌总榜 ── */}
        <aside className="flex min-w-0 flex-col gap-4">
          <div className="rounded-2xl bg-card/90 p-3 ring-1 ring-primary/25 sm:p-4">
            {/* 整块可点 → /settings(账号设置只留这一个入口);用 button 键盘和读屏才能到达 */}
            <button
              type="button"
              data-testid="profile-card"
              onClick={() => router.push("/settings")}
              aria-label="账号设置"
              className="flex w-full items-center gap-3 rounded-xl p-1 text-left transition-colors hover:bg-primary/5"
            >
              <span className="h-10 w-10 shrink-0 overflow-hidden rounded-full ring-2 ring-primary/60 sm:h-14 sm:w-14">
                {playerName ? <Avatar name={playerName} size={56} className="h-full w-full" /> : null}
              </span>
              <span className="min-w-0 flex-1">
                <span className="block truncate font-condensed text-lg font-semibold leading-tight text-card-foreground sm:text-2xl">
                  {playerName || "…"}
                </span>
                <span className="text-xs text-muted-foreground">账号设置</span>
              </span>
            </button>
            <div className="mt-2 flex flex-wrap items-end justify-between gap-2 border-t border-white/5 pt-2 sm:mt-4 sm:pt-3">
              <div>
                <p className="text-xs text-muted-foreground">积分</p>
                <p className="num font-condensed text-3xl font-bold leading-none text-primary">
                  {points === null ? "—" : points.toLocaleString()}
                </p>
              </div>
              <div className="flex flex-col items-end gap-1.5">
                {live && withdrawal === null && <RequestChips state={roomState} capacity={capacity} />}
                {live && roomState.isAdmin && <ChipLedger state={roomState} />}
                {roomState.operationMode === "trial" && <p className="text-xs text-amber-200">试运营期间仅发放初始积分</p>}
              </div>
            </div>
            {result && (
              <p
                data-testid="my-request-result"
                className={cn(
                  "mt-3 rounded-lg px-3 py-1.5 text-xs font-semibold",
                  result.outcome === "approved" ? "bg-emerald-600/80 text-white" : "bg-red-900/80 text-red-100",
                )}
              >
                筹码 +{result.amount.toLocaleString()} {result.outcome === "approved" ? "已批准并入账" : "被拒绝了"}
              </p>
            )}
            <div className="mt-3 flex items-center justify-between">
              <button type="button" className="text-sm font-medium text-primary hover:underline" onClick={() => router.push("/wallet")}>
                {withdrawal ? "查看提现进度" : "余额流水与提现"}
              </button>
              <button
                type="button"
                onClick={handleLogout}
                className="rounded-lg px-3 py-1.5 text-sm text-muted-foreground ring-1 ring-white/10 transition-colors hover:text-card-foreground hover:ring-white/25"
              >
                退出登录
              </button>
            </div>
          </div>

          {live && roomState.isAdmin && <ChipRequests state={roomState} floating={false} />}

          <div className="rounded-2xl bg-card/90 p-4 ring-1 ring-primary/25">
            <div className="flex items-baseline justify-between">
              <h2 className="font-condensed text-xl font-semibold text-card-foreground">牌桌总榜</h2>
              <button
                type="button"
                data-testid="leaderboard-more"
                onClick={() => router.push("/leaderboard")}
                className="text-sm text-primary hover:underline"
              >
                完整排行
              </button>
            </div>
            <ol className="mt-3 flex flex-col">
              {boardError ? (
                <li role="alert" className="py-2 text-sm text-amber-200">暂时无法读取排行，请打开完整排行重试。</li>
              ) : !leaderboard ? (
                <li role="status" className="py-2 text-sm text-muted-foreground">
                  {boardProgress === null ? "正在加载排行…" : `正在汇总历史牌局 · ${boardProgress}%`}
                </li>
              ) : leaderboard.length === 0 && (
                <li data-testid="leaderboard-empty" className="py-2 text-sm text-muted-foreground">首手结算后就能看到排行。</li>
              )}
              {leaderboard?.map((e) => (
                <li
                  key={e.nickname}
                  data-testid="leaderboard-entry"
                  className={cn(
                    "flex items-center gap-3 rounded-lg px-2 py-2",
                    e.nickname === me && "bg-primary/10 ring-1 ring-primary/30",
                  )}
                >
                  <span
                    className={cn(
                      "num w-5 text-center text-sm font-bold",
                      e.rank === 1 ? "text-amber-300" : e.rank === 2 ? "text-slate-300" : e.rank === 3 ? "text-orange-400" : "text-muted-foreground",
                    )}
                  >
                    {e.rank ?? "—"}
                  </span>
                  <Avatar name={e.nickname} size={28} className="h-7 w-7 shrink-0 rounded-full" />
                  <span className="min-w-0 flex-1 truncate text-sm text-card-foreground">{e.nickname}</span>
                  <span className={cn("num text-sm font-semibold", e.summary.net > 0 ? "text-emerald-300" : e.summary.net < 0 && "text-rose-300")}>
                    {e.summary.net > 0 && "+"}{e.summary.net.toLocaleString()}
                  </span>
                </li>
              ))}
            </ol>
            <p className="mt-3 text-xs leading-relaxed text-muted-foreground">按已结算牌局的净盈亏排名。</p>
            <div className="mt-3 flex justify-between gap-2 border-t border-white/10 pt-3 text-sm text-primary">
              <button type="button" onClick={() => router.push("/leaderboard?view=balances")}>余额排行</button>
              <button type="button" onClick={() => router.push("/leaderboard?view=credits")}>充值记录</button>
            </div>
          </div>
        </aside>
      </div>

      <ConnectionBanner />
    </div>
  )
}

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-baseline gap-1.5">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="num font-semibold text-card-foreground">{value}</dd>
    </div>
  )
}
