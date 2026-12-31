"use client"

import type React from "react"
import { useEffect, useState } from "react"
import { useRouter } from "next/navigation"
import { Card } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import AppNav from "@/components/AppNav"
import AvatarEditor from "@/components/media/AvatarEditor"
import MemeLibrary from "@/components/media/MemeLibrary"
import { mediaStore } from "@/store/media"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { changeNickname, fetchProfile, RestError, type Profile } from "@/transport/rest"
import { availableKey, forgetDevice } from "@/transport/device"
import { desktop } from "@/transport/desktop"
import { changeDevicePassword } from "@/transport/devicePassword"
import { getSession } from "@/transport/session"
import { setMe } from "@/store/room"
import { NEW_PASSWORD_HINT, validNewPassword } from "@/utils/newPassword"

/** 一个区块的操作结果:成功和失败共用一条提示条,免得三个表单各写两套。 */
type Feedback = { ok: boolean; text: string; warning?: string } | null

/** 昵称长度上限对齐后端 profile.py 的 _NICKNAME_MAX_LEN(超了后端只回笼统的 400)。 */
const NICKNAME_MAX_LEN = 50

/**
 * 两个信封端点共有的错误分层(service/docs/rest.md):401 是信封/会话的事,与业务无关;
 * 500 是服务端故障。业务码(403/409/400)含义各端点不同,返回 null 交给调用方自己译。
 */
function describeCommon(err: unknown): string | null {
  if (err instanceof RestError) {
    if (err.status === 401) return "会话已失效,请回登录页重新登录。"
    if (err.status === 500) return "服务器出错了,稍后再试。"
    return null
  }
  return "网络不通,检查后端是否在跑。"
}

export default function SettingsPage() {
  const router = useRouter()

  const [profile, setProfile] = useState<Profile | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)

  const [nickname, setNickname] = useState("")
  const [nicknameBusy, setNicknameBusy] = useState(false)
  const [nicknameMsg, setNicknameMsg] = useState<Feedback>(null)

  const [oldPassword, setOldPassword] = useState("")
  const [newPassword, setNewPassword] = useState("")
  const [passwordBusy, setPasswordBusy] = useState(false)
  const [passwordMsg, setPasswordMsg] = useState<Feedback>(null)

  const [remembered, setRemembered] = useState(false)
  const [kUserMsg, setKUserMsg] = useState<Feedback>(null)
  // 会话是内存态,服务端预渲染时必然为空;放 state 里等挂载后再读,免得 SSR 与首帧对不上。
  const [rotateHint, setRotateHint] = useState(false)

  useEffect(() => {
    // 会话只活在内存里(docs/transport.md §六),刷新即失;本页每个操作都要信封,没会话直接回登录页。
    const session = getSession()
    if (!session) {
      router.replace("/")
      return
    }
    setRotateHint(session.rotateHint)
    let cancelled = false
    fetchProfile()
      .then((p) => {
        if (cancelled) return
        setProfile(p)
        setNickname(p.nickname)
      })
      .catch((err) => {
        if (!cancelled) setLoadError(describeCommon(err) ?? "读取资料失败,请稍后再试。")
      })
    return () => {
      cancelled = true
    }
  }, [router])

  const handleNickname = async (e: React.FormEvent) => {
    e.preventDefault()
    setNicknameMsg(null)
    const next = nickname.trim()
    // 后端把「空 / 首尾空白 / 超长 / 与现名相同」全归成一个 400,回包分不出是哪种;
    // 所以这几种在本地先拦掉并给准话,剩下的 400 才真是意外。
    if (!next) return setNicknameMsg({ ok: false, text: "昵称不能为空。" })
    if (next.length > NICKNAME_MAX_LEN) return setNicknameMsg({ ok: false, text: `昵称最多 ${NICKNAME_MAX_LEN} 个字。` })
    if (next === profile?.nickname) return setNicknameMsg({ ok: false, text: "这就是你现在的昵称。" })

    setNicknameBusy(true)
    try {
      const res = await changeNickname(next)
      // 回包里的 nickname 是权威值(并发改名时以服务器为准),拿它回填而不是拿本地输入。
      setProfile((p) => (p ? { ...p, nickname: res.nickname } : p))
      setNickname(res.nickname)
      // 「我是谁」也要跟着改:昵称是判断哪个座位是我、哪条私信是我发的的键,
      // 不同步的话回牌桌会认不出自己的座位,私聊也会把自己当成别人。
      setMe(res.nickname)
      void mediaStore()?.refresh(true)
      setNicknameMsg({ ok: true, text: `昵称已改为「${res.nickname}」。` })
    } catch (err) {
      const common = describeCommon(err)
      if (common) setNicknameMsg({ ok: false, text: common })
      else if (err instanceof RestError && err.status === 403)
        // 昵称是服务器房间状态的键,在房中改会让键错乱,所以后端只允许大厅改。
        setNicknameMsg({ ok: false, text: "你还在房间里。昵称只能在大厅改,先离开牌桌再回来。" })
      else if (err instanceof RestError && err.status === 409)
        setNicknameMsg({ ok: false, text: "这个昵称已经被人占了,换一个。" })
      else setNicknameMsg({ ok: false, text: "昵称不合法,换一个再试。" })
    } finally {
      setNicknameBusy(false)
    }
  }

  const handlePassword = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!profile || passwordBusy) return
    setPasswordMsg(null)
    if (!validNewPassword(newPassword)) return setPasswordMsg({ ok: false, text: NEW_PASSWORD_HINT })

    setPasswordBusy(true)
    try {
      const { deviceWarning } = await changeDevicePassword(profile.name, oldPassword, newPassword)
      setOldPassword("")
      setNewPassword("")
      if (!desktop) setRemembered(availableKey(profile.name) === "remembered")
      setPasswordMsg({
        ok: true,
        text: "密码已更新。你在其它设备上的登录已被退出。当前设备继续有效，下次登录请用新密码。",
        warning: deviceWarning,
      })
    } catch (err) {
      if (!(err instanceof RestError) || err.status >= 500)
        setPasswordMsg({ ok: false, text: "未能确认改密结果。网络恢复后，请先用新密码登录，如未生效再用旧密码。" })
      else if (err.status === 403)
        setPasswordMsg({ ok: false, text: "旧密码不对(或这个账号没有启用密码登录)。" })
      else if (err.status === 400)
        setPasswordMsg({ ok: false, text: "请选择更难猜的新密码，避免使用常见密码或账号名加数字。" })
      else setPasswordMsg({ ok: false, text: describeCommon(err) ?? "请求被拒，请检查两个密码框再试。" })
    } finally {
      setPasswordBusy(false)
    }
  }

  useEffect(() => {
    if (desktop || !profile) return
    const sync = () => setRemembered(availableKey(profile.name) === "remembered")
    sync()
    window.addEventListener("storage", sync)
    return () => window.removeEventListener("storage", sync)
  }, [profile])

  const handleForget = () => {
    if (!profile || !forgetDevice(profile.name, "remembered")) {
      setKUserMsg({ ok: false, text: "无法清除登录密钥，请清除此站点的浏览器存储。" })
      return
    }
    setRemembered(false)
    setKUserMsg({ ok: true, text: "已忘记此设备。当前会话仍有效，下次登录请重新输入密钥。" })
  }

  return (
    <div className="min-h-screen relative overflow-hidden bg-background text-foreground p-4 md:p-8">
      {/* 背景花色与大厅/登录页保持同一套视觉语言 */}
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

      <div className="relative z-10 mx-auto flex max-w-3xl flex-col gap-5">
        <AppNav />
        <div className="flex items-center justify-between">
          <div>
            <p className="text-xs uppercase tracking-[0.25em] text-muted-foreground">Settings</p>
            <p className="text-2xl font-semibold text-primary">账号设置</p>
          </div>
        </div>

        {loadError && (
          <div className="rounded-lg border-2 border-destructive/50 bg-destructive/20 p-3 text-sm font-semibold">
            {loadError}
          </div>
        )}

        {/* 我的资料 */}
        <Card className="border-2 border-primary/30 bg-card/95 p-5 shadow-xl">
          <p className="text-xs uppercase tracking-[0.25em] text-muted-foreground">Profile</p>
          <p className="mb-4 text-lg font-semibold text-primary">我的资料</p>
          {profile && <AvatarEditor nickname={profile.nickname} />}
          <div className="grid gap-3 sm:grid-cols-3">
            <Field label="昵称" value={profile?.nickname} />
            <Field label="账号名" value={profile?.name} />
            {/* 这是结算后的全局积分,不是桌上筹码——桌上那份只在 StateSnapshot 里 */}
            <Field label="结算积分" value={profile ? profile.points.toLocaleString() : undefined} />
          </div>
        </Card>

        <Card className="border-2 border-primary/30 bg-card/95 p-5 shadow-xl">
          <MemeLibrary />
        </Card>

        {/* 改昵称 */}
        <Card className="border-2 border-primary/30 bg-card/95 p-5 shadow-xl">
          <p className="text-xs uppercase tracking-[0.25em] text-muted-foreground">Nickname</p>
          <p className="text-lg font-semibold text-primary">更改昵称</p>
          <p className="mt-1 text-xs text-muted-foreground">
            昵称是牌桌上别人看到的名字,也是服务器认人的键,所以只能在大厅(不在任何房间时)改。
          </p>
          <form onSubmit={handleNickname} className="mt-4 flex flex-col gap-3 sm:flex-row sm:items-end">
            <div className="flex-1 space-y-2">
              <Label htmlFor="nickname" className="text-xs uppercase tracking-[0.18em] text-muted-foreground">
                新昵称
              </Label>
              <Input
                id="nickname"
                value={nickname}
                onChange={(e) => setNickname(e.target.value)}
                maxLength={NICKNAME_MAX_LEN}
                disabled={nicknameBusy || !profile}
                className="h-10 border-primary/40 bg-black/30"
              />
            </div>
            <Button
              type="submit"
              disabled={nicknameBusy || !profile}
              className="h-10 bg-primary font-semibold text-primary-foreground hover:bg-primary/90"
            >
              {nicknameBusy ? "提交中..." : "保存昵称"}
            </Button>
          </form>
          <Notice msg={nicknameMsg} />
        </Card>

        {/* 改密码 */}
        <Card className="border-2 border-primary/30 bg-card/95 p-5 shadow-xl">
          <p className="text-xs uppercase tracking-[0.25em] text-muted-foreground">Password</p>
          <p className="text-lg font-semibold text-primary">修改密码</p>
          <p id="new-password-hint" className="mt-1 text-xs text-muted-foreground">
            {NEW_PASSWORD_HINT} 请避开常见密码。修改后，其它设备会退出登录。
            {desktop ? "若下次登录无法解锁，请在登录页选择「换账号或密钥」。"
              : "再次登录时，若无法解锁已保存的密钥，请用旧密码解锁一次，或重新输入 K_user。"}
          </p>
          <form onSubmit={handlePassword} className="mt-4 grid gap-3 sm:grid-cols-2">
            <div className="space-y-2">
              <Label htmlFor="old-password" className="text-xs uppercase tracking-[0.18em] text-muted-foreground">
                旧密码
              </Label>
              <Input
                id="old-password"
                type="password"
                required
                autoComplete="current-password"
                value={oldPassword}
                onChange={(e) => setOldPassword(e.target.value)}
                disabled={passwordBusy || !profile}
                className="h-10 border-primary/40 bg-black/30"
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="new-password" className="text-xs uppercase tracking-[0.18em] text-muted-foreground">
                新密码
              </Label>
              <Input
                id="new-password"
                type="password"
                required
                aria-describedby="new-password-hint"
                autoComplete="new-password"
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                disabled={passwordBusy || !profile}
                className="h-10 border-primary/40 bg-black/30"
              />
            </div>
            <div className="sm:col-span-2">
              <Button
                type="submit"
                disabled={passwordBusy || !profile}
                className="h-10 bg-primary font-semibold text-primary-foreground hover:bg-primary/90"
              >
                {passwordBusy ? "提交中..." : "保存密码"}
              </Button>
            </div>
          </form>
          <Notice msg={passwordMsg} />
        </Card>

        {/* 换 K_user */}
        <Card className="border-2 border-primary/30 bg-card/95 p-5 shadow-xl">
          <p className="text-xs uppercase tracking-[0.25em] text-muted-foreground">K_user</p>
          <p className="text-lg font-semibold text-primary">更换 K_user 密钥</p>
          <p className="mt-1 text-xs text-muted-foreground">
            {desktop ? "请退出登录，在登录页选择「换账号或密钥」，按提示输入账号和管理员发放的新密钥。"
              : "管理员通常每 90 天更换一次密钥。下次登录时输入账号，选择“换一把 K_user 密钥”，再输入新的 32 位十六进制密钥。登录成功后，浏览器才会替换此账号的旧密钥。"}
          </p>
          {rotateHint && (
            // 登录时服务器是用宽限期内的旧钥认出你的,宽限期一过这把就废了。
            <p className="mt-3 rounded-lg border-2 border-primary/50 bg-primary/15 p-3 text-sm font-semibold">
              你这次登录用的是旧钥匙,请尽快向管理员要新的换上。
            </p>
          )}
          {!desktop && remembered && (
            <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
              <p className="text-xs text-muted-foreground">浏览器已记住此账号的密钥，退出后仍保留。</p>
              <Button type="button" variant="outline" disabled={passwordBusy} onClick={handleForget}>忘记此设备</Button>
            </div>
          )}
          <Notice msg={kUserMsg} />
        </Card>
      </div>
    </div>
  )
}

/** 资料里的只读一项。value 还没到就显示占位,不拿空串冒充「没有」。 */
function Field({ label, value }: { label: string; value?: string }) {
  return (
    <div className="rounded-lg bg-secondary/50 p-3">
      <p className="text-[10px] uppercase tracking-[0.22em] text-muted-foreground">{label}</p>
      <p className="mt-1 text-base font-semibold text-card-foreground">{value ?? "…"}</p>
    </div>
  )
}

function Notice({ msg }: { msg: Feedback }) {
  if (!msg) return null
  return (
    <div role="status"
      className={`mt-3 rounded-lg border-2 p-3 text-sm font-semibold ${
        msg.ok ? "border-primary/50 bg-primary/15" : "border-destructive/60 bg-destructive/20"
      }`}
    >
      {msg.text}
      {msg.warning && <p className="mt-2 text-amber-200">{msg.warning}</p>}
    </div>
  )
}
