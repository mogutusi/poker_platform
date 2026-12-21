"use client"

import { useEffect, useMemo, useState } from "react"
import { useRouter } from "next/navigation"
import Image from "next/image"
import {
  fetchLeaderboard,
  fetchProfile,
  fetchRooms,
  logout,
  type LeaderboardEntry,
  type RoomMeta,
} from "@/transport/rest"
import { getSession, endSession } from "@/transport/session"
import { connectLobby, endLocalState } from "@/store/actions"
import { setMe } from "@/store/room"
import Avatar from "@/components/Avatar"
import PlayerInfoCard from "@/components/PlayerInfoCard"
import { TABLE_SEAT_SPOTS } from "@/components/tableSeats"
import ConnectionBanner from "@/components/ConnectionBanner"
import AppNav from "@/components/AppNav"
import { cn } from "@/lib/utils"
import gamingTableBg from "@/pics/game-table.jpg"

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
 * 旁边只有两样安静的东西:自己的积分,和积分榜前几名。
 */
export default function LobbyPage() {
  const router = useRouter()
  const [playerName, setPlayerName] = useState<string>("")
  const [points, setPoints] = useState<number | null>(null)
  const [joiningSeat, setJoiningSeat] = useState<number | null>(null)

  // 排行榜来自 POST /leaderboard(走加密信封,需已登录 —— 0094 收编)。它排的是结算后的全局积分,不含桌上筹码。
  const [leaderboard, setLeaderboard] = useState<LeaderboardEntry[]>([])
  const [rooms, setRooms] = useState<RoomMeta[]>([])
  const [roomName, setRoomName] = useState("dev")
  const [loadError, setLoadError] = useState<string | null>(null)
  /** 桌子只画一张,但不写死是哪一张:默认第一间,多间时上方的页签可以切。 */
  const [roomIndex, setRoomIndex] = useState(0)

  // 房间列表可能在切换过程中被刷新变短,所以每次读都夹一下,不靠 setState 去纠正。
  const activeIndex = rooms.length === 0 ? 0 : Math.min(roomIndex, rooms.length - 1)
  const room = rooms[activeIndex] ?? null

  /** 桌上的座位:谁坐哪、桌上多少筹码,都取自房间列表。还没有房间时画一张 9 座的空桌。 */
  const seats = useMemo(() => {
    const total = room?.max_seats ?? 9
    return Array.from({ length: total }, (_, i) => {
      const taken = room?.seats?.find((s) => s.seat_position === i)
      return { number: i + 1, player: taken ? { id: taken.nickname, name: taken.nickname, points: taken.points } : undefined }
    })
  }, [room])

  useEffect(() => {
    // 会话只活在内存里(见 docs/transport.md §六),刷新页面就没了,回登录页重登。
    if (!getSession()) {
      router.replace("/")
      return
    }
    let cancelled = false

    // 大厅也挂着 ws:账号在别处登录 / 会话失效时大厅也能及时退回登录页。
    // 不在离开大厅时断开——去牌桌那一跳要接着用这条连接(见 transport/ws.ts 的复用)。
    connectLobby((reason) => router.replace(`/?reason=${reason}`))

    // 房间/排行榜与 /user/me 分开发:/user/me 失败只是积分卡少两个字段,不该把整个大厅打成「加载失败」。
    Promise.all([fetchRooms(), fetchLeaderboard(LEADERBOARD_PREVIEW)])
      .then(([roomList, board]) => {
        if (cancelled) return
        setRooms(roomList)
        setLeaderboard(board)
        if (roomList[0]) setRoomName(roomList[0].id)
      })
      .catch(() => {
        if (!cancelled) setLoadError("读取大厅数据失败,请确认后端已启动。")
      })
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
        // 牌桌要判「哪个座位是我的、哪句聊天是我说的」,都读这一个 me。
        setMe(profile.nickname, profile.is_admin ?? false)
      })
      .catch(() => {
        /* 摘要缺失比整页报错好:积分卡显示占位。 */
      })

    return () => {
      cancelled = true
      clearInterval(poll)
    }
  }, [router])

  /** 进房走 ws 的 join_room;房不存在后端会就地建房。 */
  const handleEnterRoom = (roomId: string) => {
    router.push(`/game?room=${encodeURIComponent(roomId)}`)
  }

  /** 点空座 = 进房并直接坐到这个座位(牌桌页读 ?seat=);点有人的座位就只是进房观战。 */
  const handleSeatClick = (seatNumber: number) => {
    if (!room) return
    setJoiningSeat(seatNumber)
    const taken = room.seats?.some((s) => s.seat_position === seatNumber - 1)
    router.push(`/game?room=${encodeURIComponent(room.id)}${taken ? "" : `&seat=${seatNumber}`}`)
  }

  const handleLogout = () => {
    // 先告诉服务器吊销这个会话,再清本地(0097 / BUG-8)。best-effort:吊销失败也照样退出。
    // **顺序是必须的**:logout() 同步地读会话、封好帧,之后才 await fetch,所以必须排在 endSession() 之前。
    void logout().catch(() => undefined)
    endLocalState()
    endSession()
    router.replace("/")
  }

  const typed = roomName.trim()
  const typedExists = rooms.some((r) => r.id === typed)
  const me = playerName

  return (
    <div className="relative min-h-screen overflow-hidden bg-background p-4 text-foreground md:p-8">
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

      <AppNav className="relative z-20 mx-auto mb-6 max-w-7xl" />

      <div className="relative z-10 mx-auto grid max-w-7xl gap-6 lg:grid-cols-[minmax(0,1fr)_300px]">
        {/* ── 桌子 ── */}
        <section aria-label="牌桌" className="flex min-w-0 flex-col gap-3">
          {/* 房间页签:多间时才出现,每间带着在座人数 */}
          {rooms.length > 1 && (
            <div className="flex flex-wrap gap-1.5" role="tablist" aria-label="选择房间">
              {rooms.map((r, i) => (
                <button
                  key={r.id}
                  type="button"
                  role="tab"
                  aria-selected={i === activeIndex}
                  onClick={() => {
                    setRoomIndex(i)
                    setRoomName(r.id)
                  }}
                  className={cn(
                    "rounded-full px-3.5 py-1 text-sm transition-colors",
                    i === activeIndex
                      ? "bg-primary font-semibold text-primary-foreground"
                      : "bg-card/80 text-muted-foreground ring-1 ring-primary/25 hover:text-card-foreground",
                  )}
                >
                  {r.id}
                  <span className="num ml-1.5 opacity-70">
                    {r.seated}/{r.max_seats}
                  </span>
                </button>
              ))}
            </div>
          )}

          {/* 桌况:一行,全部取自 RoomMeta */}
          <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-2">
            <h1 className="font-condensed text-4xl font-semibold leading-none text-primary">
              {room ? room.id : "还没有开桌"}
            </h1>
            {room && (
              <dl className="flex flex-wrap gap-x-5 gap-y-1 text-sm">
                <Fact label="盲注" value={`${room.small_blind}/${room.big_blind}`} />
                <Fact label="买入" value={room.buy_in.toLocaleString()} />
                <Fact label="在座" value={`${room.seated}/${room.max_seats}`} />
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

          {/* 桌子本体:牌桌页同一张照片,同一套座位点位 */}
          <div className="relative w-full" style={{ aspectRatio: "16/9", containerType: "inline-size" }}>
            {/* 照片是 3:2,放进 16:9 两侧会留空;不加框,让留空直接融进页面背景 */}
            <Image
              src={gamingTableBg}
              alt=""
              fill
              priority
              className="rounded-2xl object-contain brightness-[0.78]"
              sizes="(min-width: 1024px) 900px, 100vw"
            />

            {/* 房名印在台呢中间,像牌室的桌标 */}
            <div className="pointer-events-none absolute left-1/2 top-[47%] flex -translate-x-1/2 -translate-y-1/2 flex-col items-center text-center">
              {room ? (
                <>
                  {/* 字号跟着桌子宽度和房名长短走,长名字也保持一行、不出台呢 */}
                  <span
                    className="whitespace-nowrap font-condensed font-bold leading-none tracking-wide text-[#f3d98b]/25"
                    style={{ fontSize: `min(5rem, ${Math.min(11, 70 / Math.max(1, room.id.length))}cqw)` }}
                  >
                    {room.id}
                  </span>
                  <span className="mt-1.5 whitespace-nowrap text-[min(0.875rem,1.6cqw)] tracking-[0.3em] text-[#f3d98b]/35">
                    无限注德州扑克
                  </span>
                </>
              ) : (
                <>
                  <span className="font-condensed text-3xl font-semibold text-[#f3d98b]/70 sm:text-4xl">桌上还没人</span>
                  <span className="mt-1 text-sm text-[#f3d98b]/60">在下面起个名字,开一桌</span>
                </>
              )}
            </div>

            {seats.map((seat) => {
              const spot = TABLE_SEAT_SPOTS[seat.number] ?? { left: 50, top: 50 }
              return (
                <div
                  key={seat.number}
                  className="absolute -translate-x-1/2 -translate-y-1/2"
                  style={{ left: `${spot.left}%`, top: `${spot.top}%` }}
                >
                  {seat.player ? (
                    <button
                      type="button"
                      onClick={() => handleSeatClick(seat.number)}
                      title={`进房观战(${seat.player.name} 在 ${seat.number} 号位)`}
                      className="block rounded-lg focus-visible:outline-2 focus-visible:outline-primary"
                    >
                      <PlayerInfoCard
                        player={seat.player}
                        isCurrentPlayer={seat.player.name === me}
                        className="pointer-events-none scale-[0.8] sm:scale-90"
                      />
                    </button>
                  ) : (
                    <button
                      type="button"
                      data-lobby-seat={seat.number}
                      disabled={!room || joiningSeat !== null}
                      onClick={() => handleSeatClick(seat.number)}
                      title={room ? `坐到 ${seat.number} 号位` : "先开一桌"}
                      className={cn(
                        "flex h-11 w-11 flex-col items-center justify-center rounded-full border-2 border-dashed text-[11px] font-semibold leading-tight transition-colors sm:h-14 sm:w-14 sm:text-xs",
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

          {/*
            进房 / 开桌:房间是动态创建的,进一个不存在的房名后端就地建房(service/docs/core.md 房间生命周期)。
            所以必须有这个入口,否则空大厅时点哪儿都进不去。按钮文案随「这个名字有没有房」变。
          */}
          <form
            className="flex flex-wrap items-center gap-2"
            onSubmit={(e) => {
              e.preventDefault()
              if (typed) handleEnterRoom(typed)
            }}
          >
            <input
              aria-label="房间名"
              value={roomName}
              onChange={(e) => setRoomName(e.target.value)}
              placeholder="房间名"
              className="h-10 min-w-0 flex-1 rounded-lg border border-primary/30 bg-card/80 px-3 text-sm text-card-foreground placeholder:text-muted-foreground focus:border-primary focus:outline-none sm:max-w-xs"
            />
            <button
              type="submit"
              data-testid="enter-room"
              disabled={!typed}
              className="h-10 rounded-lg bg-primary px-5 font-condensed text-lg font-semibold text-primary-foreground transition-[filter] hover:brightness-110 disabled:opacity-40"
            >
              {typedExists ? "进入这桌" : "开一桌"}
            </button>
            <p className="text-xs text-muted-foreground">
              {room ? "点桌上的空位直接坐下,点有人的座位进去观战。" : "起个名字就能开一桌,朋友输同一个名字就能进来。"}
            </p>
          </form>

          {loadError && (
            <p role="alert" className="rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive">
              {loadError}
            </p>
          )}
        </section>

        {/* ── 侧栏:我的积分 + 积分榜 ── */}
        <aside className="flex flex-col gap-4">
          <div className="rounded-2xl bg-card/90 p-4 ring-1 ring-primary/25">
            {/* 整块可点 → /settings(账号设置只留这一个入口);用 button 键盘和读屏才能到达 */}
            <button
              type="button"
              data-testid="profile-card"
              onClick={() => router.push("/settings")}
              aria-label="账号设置"
              className="flex w-full items-center gap-3 rounded-xl p-1 text-left transition-colors hover:bg-primary/5"
            >
              <span className="h-14 w-14 shrink-0 overflow-hidden rounded-full ring-2 ring-primary/60">
                {playerName ? <Avatar name={playerName} size={56} className="h-full w-full" /> : null}
              </span>
              <span className="min-w-0 flex-1">
                <span className="block truncate font-condensed text-2xl font-semibold leading-tight text-card-foreground">
                  {playerName || "…"}
                </span>
                <span className="text-xs text-muted-foreground">账号设置</span>
              </span>
            </button>
            <div className="mt-4 flex items-end justify-between border-t border-white/5 pt-3">
              <div>
                <p className="text-xs text-muted-foreground">积分</p>
                <p className="num font-condensed text-3xl font-bold leading-none text-primary">
                  {points === null ? "—" : points.toLocaleString()}
                </p>
              </div>
              <button
                type="button"
                onClick={handleLogout}
                className="rounded-lg px-3 py-1.5 text-sm text-muted-foreground ring-1 ring-white/10 transition-colors hover:text-card-foreground hover:ring-white/25"
              >
                退出登录
              </button>
            </div>
          </div>

          <div className="rounded-2xl bg-card/90 p-4 ring-1 ring-primary/25">
            <div className="flex items-baseline justify-between">
              <h2 className="font-condensed text-xl font-semibold text-card-foreground">积分榜</h2>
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
              {leaderboard.length === 0 && <li className="py-2 text-sm text-muted-foreground">还没有人上榜。</li>}
              {leaderboard.map((e) => (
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
                    {e.rank}
                  </span>
                  <Avatar name={e.nickname} size={28} className="h-7 w-7 shrink-0 rounded-full" />
                  <span className="min-w-0 flex-1 truncate text-sm text-card-foreground">{e.nickname}</span>
                  <span className="num text-sm font-semibold text-card-foreground">{e.points.toLocaleString()}</span>
                </li>
              ))}
            </ol>
            {/* 口径必须写:排的是结算后的全局积分,买进牌桌的筹码不在里面(service/docs/rest.md) */}
            <p className="mt-3 text-[11px] leading-relaxed text-muted-foreground">按结算后的积分排,不含桌上筹码。</p>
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
