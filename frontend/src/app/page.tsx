"use client"

import type React from "react"
import { useEffect, useRef, useState } from "react"
import { useRouter } from "next/navigation"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { UpdateDialog, type UpdatePhase } from "@/components/UpdateDialog"
import { login, LoginError } from "@/transport/login"
import { desktop, desktopProfile, type DesktopProfile } from "@/transport/desktop"
import { availableKey, forgetDevice, type KeyChoice, type KeySource } from "@/transport/device"
import pokerRoomBg from "@/pics/poker-room.webp"
import "./login-mobile.css"

export default function PokerLoginPage() {
  const router = useRouter()
  const [username, setUsername] = useState("")
  const [password, setPassword] = useState("")
  const [kUser, setKUser] = useState("")
  const [savedKey, setSavedKey] = useState<KeySource | null>(null)
  const [useSaved, setUseSaved] = useState(false)
  // 其它设备改密后，本机可能需要上次保存 K_user 时的密码。null 表示按正常方式登录。
  const [unlockPassword, setUnlockPassword] = useState<string | null>(null)
  const submitting = useRef(false)
  const [retryUntil, setRetryUntil] = useState(0)
  const [retryAccount, setRetryAccount] = useState("")
  const [retrySeconds, setRetrySeconds] = useState(0)
  const secondsLeft = retryAccount === username ? retrySeconds : 0
  const [isHovered, setIsHovered] = useState(false)
  const [isLoading, setIsLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [ready, setReady] = useState(false)
  const [profile, setProfile] = useState<DesktopProfile | null>(null)
  const platform = profile?.platform ?? "windows"
  const [rebinding, setRebinding] = useState(false)
  const [updatePhase, setUpdatePhase] = useState<UpdatePhase | null>(null)

  useEffect(() => {
    if (!desktop) setReady(true)
    // 被服务器断开时,是带着原因跳回这一页的(见 transport/ws.ts)。不说清楚的话,用户看到的
    // 只是「莫名其妙回到了登录页」。用 location 读而不是 useSearchParams:后者会逼整棵子树进
    // Suspense 边界(Next 15 的要求,0077 在 /game 上踩过)。
    const reason = new URLSearchParams(window.location.search).get("reason")
    if (reason === "displaced") setNotice("这个账号刚在别处登录,本页的连接已被接管。")
    else if (reason === "expired") setNotice("会话已过期,请重新登录。")
    if (!desktop) return
    let current = true
    desktopProfile().then(profile => {
      if (!current) return
      setUsername(profile.name)
      setProfile(profile)
      setReady(true)
      if (profile.restartRequired) {
        // 窗口刷新时沿用 Go 已校验的更新状态，不再要求登录或重新下载。
        submitting.current = true
        setPassword("")
        setUpdatePhase("restart")
      }
    }).catch(() => {
      if (current) setError("无法读取绑定账号，请重试。")
    })
    return () => { current = false }
  }, [])

  useEffect(() => {
    if (desktop) return
    const syncDevice = () => {
      const source = availableKey(username)
      if (source !== savedKey) {
        setSavedKey(source)
        setUseSaved(source === "remembered")
        setUnlockPassword(null)
      }
    }
    syncDevice()
    window.addEventListener("storage", syncDevice)
    return () => window.removeEventListener("storage", syncDevice)
  }, [username, savedKey])

  useEffect(() => {
    if (!retryUntil) return
    const timer = window.setInterval(() => {
      const seconds = Math.max(0, Math.ceil((retryUntil - Date.now()) / 1000))
      setRetrySeconds(seconds)
      if (!seconds) setRetryUntil(0)
    }, 1000)
    return () => window.clearInterval(timer)
  }, [retryUntil])

  const handleForget = () => {
    if (!savedKey || !forgetDevice(username, savedKey)) {
      setError("无法清除登录密钥，请清除此站点的浏览器存储。")
      return
    }
    setSavedKey(null)
    setPassword("")
    setKUser("")
    setUseSaved(false)
    setUnlockPassword(null)
    setError(null)
    setNotice("已忘记此设备，请重新输入登录密钥。")
  }

  const handleRebind = async () => {
    if (!desktop || !ready || submitting.current) return
    submitting.current = true
    setRebinding(true)
    setError(null)
    setNotice(null)
    try {
      // 取消时原生客户端返回原账号。即使只换了密钥，也请玩家重新输入密码。
      const next = await desktopProfile("Rebind")
      setPassword("")
      setUsername(next.name)
      setProfile(next)
    } catch {
      setError(platform === "windows" ? "未能更换账号或密钥，已保留原账号。请查看控制台提示后重试。"
        : "未能更换账号或密钥，已保留原账号。请重试。")
    } finally {
      submitting.current = false
      setRebinding(false)
    }
  }

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!ready || rebinding || submitting.current || secondsLeft > 0) return
    submitting.current = true
    setError(null)
    setNotice(null)
    setIsLoading(true)

    try {
      if (desktop) {
        await login(username, password, undefined, () => {
          setPassword("")
          setUpdatePhase("updating")
        })
      } else {
        const choice: KeyChoice = useSaved && savedKey ? { use: savedKey } : { key: kUser }
        if ("use" in choice && choice.use === "remembered" && unlockPassword !== null) {
          choice.unlockPassword = unlockPassword
        }
        await login(username, password, choice)
      }
      setKUser("")
      setPassword("")
      setUnlockPassword(null)
      router.replace("/lobby")
    } catch (err) {
      if (desktop && err instanceof LoginError && err.kind === "restart") {
        // 保持旧版登录和换绑锁定。只有弹窗确认按钮可以请求进程重启。
        setPassword("")
        setIsLoading(false)
        setUpdatePhase("restart")
        return
      }
      submitting.current = false
      setIsLoading(false)
      setUnlockPassword(value => value === null ? null : "")
      if (desktop && err instanceof LoginError && err.kind === "update") {
        // Go 已切换静态页面。旧页面不持有新会话，刷新后由玩家重新登录。
        setPassword("")
        window.location.reload()
        return
      }
      setUpdatePhase(null)
      if (err instanceof LoginError && err.retryAfter) {
        setRetryAccount(username)
        setRetryUntil(Date.now() + err.retryAfter * 1000)
        setRetrySeconds(err.retryAfter)
      } else if (!desktop && err instanceof LoginError && err.kind === "unlock") {
        setError(unlockPassword === null
          ? "无法解锁本机密钥。请检查密码，若在别处改过密码，请选择“用旧密码解锁”，也可以重新输入 K_user。"
          : "旧密码未能解锁本机密钥。请核对旧密码，或选择“换一把 K_user 密钥”重新输入密钥。")
      } else {
        setError(err instanceof LoginError ? err.message : "登录失败，请稍后重试。")
        if (err instanceof LoginError && err.kind === "no_key") {
          setUseSaved(false)
          setUnlockPassword(null)
        }
      }
    }
  }

  return (
      <div data-login-platform={profile?.platform}
        className="min-h-screen relative overflow-hidden flex items-center justify-center p-4"
        style={{
          backgroundColor: "#17100b",
          backgroundImage: `url(${pokerRoomBg.src})`,
          backgroundSize: "cover",
          backgroundPosition: "center",
          backgroundRepeat: "no-repeat",
          backgroundAttachment: "fixed",
        }}
      >
        {/* Subtle vignette overlay */}
        <div className="absolute inset-0 bg-gradient-radial from-transparent via-black/20 to-black/40 z-0"></div>

        {/* Gaming-style login form */}
        <div className="w-full max-w-md relative z-10 mt-4 sm:mt-8">
          <form onSubmit={handleLogin} className="space-y-5">
            {error && (
              <div role="alert"
                className="p-4 text-sm bg-red-900/80 backdrop-blur-md border-2 border-red-500/50 rounded-lg text-white font-semibold"
                style={{
                  textShadow: "0 0 10px rgba(239, 68, 68, 0.8), 0 0 20px rgba(239, 68, 68, 0.4)",
                  boxShadow: "0 0 20px rgba(239, 68, 68, 0.3), inset 0 0 20px rgba(239, 68, 68, 0.1)"
                }}
              >
                {error}
              </div>
            )}
            <div className="login-field space-y-3">
              <Label 
                htmlFor="username" 
                className="text-white font-bold text-lg tracking-wider uppercase"
                style={{
                  textShadow: "0 0 10px rgba(212, 175, 55, 0.8), 0 2px 4px rgba(0, 0, 0, 0.8)",
                  fontFamily: "var(--font-orbitron), 'Arial Black', sans-serif",
                  letterSpacing: "0.15em"
                }}
              >
                  <p className='text-amber-100'>
                      Username
                  </p>
              </Label>
              <Input
                  id="username"
                  type="text"
                  readOnly={desktop}
                  autoComplete={desktop ? "off" : "username"}
                  value={username}
                  onChange={(e) => {
                    if (desktop) return
                    setUsername(e.target.value)
                    setPassword("")
                    setKUser("")
                    setUnlockPassword(null)
                    setError(null)
                    const source = availableKey(e.target.value)
                    setSavedKey(source)
                    setUseSaved(source === "remembered")
                  }}
                  required
                  disabled={!ready || isLoading}
                  className="h-12 bg-black/20 backdrop-blur-sm border-2 rounded-lg text-white placeholder:text-orange-200/60 focus:ring-0 transition-all font-semibold input-shine"
                  style={{
                    fontFamily: "var(--font-orbitron), monospace",
                    // TO CHANGE BORDER COLOR: Change rgba(251, 145, 88, ...) values
                    // Current: rgba(251, 145, 88, 0.79) - Orange/Coral
                    // Gold: rgba(212, 175, 55, 0.6) | Blue: rgba(59, 130, 246, 0.6) | Red: rgba(239, 68, 68, 0.6)
                    borderColor: "rgba(251, 145, 88, 0.79)",
                    // Override focus border
                    outline: "none",
                  }}
                  onFocus={(e) => {
                    e.target.style.borderColor = "rgba(251, 145, 88, 1)";
                  }}
                  onBlur={(e) => {
                    e.target.style.borderColor = "rgba(251, 145, 88, 0.79)";
                  }}
              />
            </div>
            <div className="login-field space-y-3">
              <Label 
                htmlFor="password" 
                className="text-white font-bold text-lg tracking-wider uppercase"
                style={{
                  textShadow: "0 0 10px rgba(212, 175, 55, 0.8), 0 2px 4px rgba(0, 0, 0, 0.8)",
                  fontFamily: "var(--font-orbitron), 'Arial Black', sans-serif",
                  letterSpacing: "0.15em"
                }}
              >
                <p className='text-amber-100'>
                    {unlockPassword === null ? "Password" : "当前登录密码"}
                </p>
              </Label>
              <Input
                  id="password"
                  type="password"
                  autoComplete="off"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  required
                  disabled={!ready || isLoading || rebinding}
                  className="h-12 bg-black/20 backdrop-blur-sm border-2 rounded-lg text-white placeholder:text-orange-200/60 focus:ring-0 transition-all font-semibold input-shine"
                  style={{
                    fontFamily: "var(--font-orbitron), monospace",
                    // TO CHANGE BORDER COLOR: Change rgba(251, 145, 88, ...) values
                    // Current: rgba(251, 145, 88, 0.79) - Orange/Coral
                    // Gold: rgba(212, 175, 55, 0.6) | Blue: rgba(59, 130, 246, 0.6) | Red: rgba(239, 68, 68, 0.6)
                    borderColor: "rgba(251, 145, 88, 0.79)",
                    // Override focus border
                    outline: "none",
                  }}
                  onFocus={(e) => {
                    e.target.style.borderColor = "rgba(251, 145, 88, 1)";
                  }}
                  onBlur={(e) => {
                    e.target.style.borderColor = "rgba(251, 145, 88, 0.79)";
                  }}
              />
            </div>

            {!desktop && !useSaved && (
              <div className="space-y-3">
                <Label
                  htmlFor="kuser"
                  className="text-white font-bold text-lg tracking-wider uppercase"
                  style={{
                    textShadow: "0 0 10px rgba(212, 175, 55, 0.8), 0 2px 4px rgba(0, 0, 0, 0.8)",
                    fontFamily: "var(--font-orbitron), 'Arial Black', sans-serif",
                    letterSpacing: "0.15em"
                  }}
                >
                  <p className='text-amber-100'>
                      K_user 密钥
                  </p>
                </Label>
                <Input
                    id="kuser"
                    type="password"
                    autoComplete="off"
                    value={kUser}
                    onChange={(e) => setKUser(e.target.value)}
                    required
                    disabled={!ready || isLoading}
                    placeholder="管理员发给你的 32 位十六进制"
                    className="h-12 bg-black/20 backdrop-blur-sm border-2 rounded-lg text-white placeholder:text-orange-200/60 focus:ring-0 transition-all font-semibold input-shine"
                    style={{
                      fontFamily: "var(--font-orbitron), monospace",
                      borderColor: "rgba(251, 145, 88, 0.79)",
                      outline: "none",
                    }}
                    onFocus={(e) => {
                      e.target.style.borderColor = "rgba(251, 145, 88, 1)";
                    }}
                    onBlur={(e) => {
                      e.target.style.borderColor = "rgba(251, 145, 88, 0.79)";
                    }}
                />
              </div>
            )}

            <div className="login-binding space-y-2 rounded-lg bg-black/45 px-4 py-3 text-sm text-amber-50 backdrop-blur-sm">
              {desktop ? (
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p role="status" className="flex-1 basis-44 text-xs leading-5 text-amber-100/90">
                    {rebinding ? (platform === "windows" ? "请在启动器控制台输入账号和密钥。留空按回车可取消。"
                      : "请在弹出的绑定窗口中输入账号和密钥。")
                      : !ready ? (error ? "账号读取失败。" : "正在读取账号…")
                      : profile?.pending ? "客户端已更新，请输入刚才的密码继续登录。"
                      : profile?.saved ? "已绑定本机账号，请输入游戏密码。"
                      : "首次登录成功后，客户端会用游戏密码加密保存密钥。"}
                  </p>
                  {!ready && error ? (
                    <button type="button" onClick={() => window.location.reload()}
                      className="text-amber-200 underline underline-offset-4">重新读取账号</button>
                  ) : (
                    <button type="button" onClick={handleRebind} disabled={!ready || isLoading || rebinding}
                      className="text-amber-200 underline underline-offset-4 disabled:opacity-60">换账号或密钥</button>
                  )}
                </div>
              ) : useSaved ? (
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span>{savedKey === "legacy" ? "将使用本机原有密钥" : "已记住此账号的密钥"}</span>
                  <button type="button" disabled={isLoading}
                    onClick={() => { setUseSaved(false); setUnlockPassword(null); setError(null) }}
                    className="text-amber-200 underline underline-offset-4">换一把 K_user 密钥</button>
                </div>
              ) : (
                <>
                  {savedKey && (
                    <button type="button" disabled={isLoading || !username}
                      onClick={() => { setUseSaved(true); setKUser(""); setError(null) }}
                      className="w-full rounded-md border border-amber-300/80 bg-amber-950/75 px-3 py-2 font-semibold text-amber-100 hover:bg-amber-900 disabled:opacity-70">
                      {savedKey === "legacy" ? "使用本机原有密钥" : "使用已保存的密钥"}
                    </button>
                  )}
                  <p className="text-xs leading-5 text-amber-100/90">
                    {savedKey === "legacy" && "输入账号后可选用原有密钥，无需重填。"}
                    登录成功后，浏览器会用登录密码加密保存密钥，退出后仍保留。请只在个人设备上使用。
                  </p>
                </>
              )}
              {!desktop && useSaved && savedKey === "remembered" && (
                <div className="space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-amber-100/90">在别处改过密码？</span>
                    <button type="button" id="toggle-unlock-password" disabled={isLoading}
                      aria-expanded={unlockPassword !== null} aria-controls="device-unlock"
                      onClick={() => { setUnlockPassword(unlockPassword === null ? "" : null); setError(null) }}
                      className="text-amber-200 underline underline-offset-4">
                      {unlockPassword === null ? "用旧密码解锁" : "取消旧密码解锁"}
                    </button>
                  </div>
                  <div id="device-unlock" hidden={unlockPassword === null} className="space-y-2 pt-1">
                    {unlockPassword !== null && (
                      <>
                        <Label htmlFor="unlock-password" className="font-bold text-amber-100">本机旧密码</Label>
                        <Input id="unlock-password" type="password" autoComplete="off" required
                          value={unlockPassword} onChange={e => setUnlockPassword(e.target.value)}
                          disabled={isLoading} aria-describedby="unlock-hint"
                          className="h-11 rounded-lg border-2 border-orange-300/80 bg-black/40 text-white" />
                        <p id="unlock-hint" className="text-xs leading-5 text-amber-100/90">
                          输入上次在本机保存密钥时的密码，仅用于本机解锁。忘了旧密码，可选择“换一把 K_user 密钥”重新输入密钥。
                        </p>
                      </>
                    )}
                  </div>
                </div>
              )}
              {!desktop && savedKey && (
                <button type="button" disabled={isLoading} onClick={handleForget}
                  className="text-amber-200 underline underline-offset-4">忘记此设备</button>
              )}
            </div>

            {notice && (
              <div className="p-3 text-sm bg-amber-900/70 backdrop-blur-md border-2 border-amber-500/50 rounded-lg text-amber-50 font-semibold">
                {notice}
              </div>
            )}

            {secondsLeft > 0 && (
              <p role="status" className="rounded-lg bg-amber-950/90 p-3 text-sm text-amber-100">
                登录请求较多，请在 {secondsLeft} 秒后重试。
              </p>
            )}

            <Button
                type="submit"
                className="w-full h-16 text-xl font-black uppercase tracking-widest relative overflow-hidden group transition-all duration-300"
                style={{
                  // TO CHANGE BUTTON BACKGROUND: Change the gradient colors
                  // Transparent: background: "rgba(0, 0, 0, 0.2)"
                  // Solid: "linear-gradient(135deg, #f6f343 0%, #f9f75a 50%, #f6f343 100%)"
                  background: "rgba(0, 0, 0, 0.2)",
                  backdropFilter: "blur(8px)",
                  // TO CHANGE BORDER COLOR: #f6f343 (Yellow) = rgba(246, 243, 67, ...)
                  // Current: #f6f343 | Gold: rgba(212, 175, 55, 0.8) | Blue: rgba(59, 130, 246, 0.8)
                  border: "2px solid #f6f343",
                  boxShadow: "0 0 30px rgba(246, 243, 67, 0.6), 0 0 60px rgba(246, 243, 67, 0.3), inset 0 0 20px rgba(246, 243, 67, 0.2)",
                  textShadow: "0 0 10px rgba(246, 243, 67, 0.8), 0 2px 4px rgba(0, 0, 0, 0.8)",
                  fontFamily: "var(--font-orbitron), 'Arial Black', sans-serif",
                  color: "#f6f343",
                  transform: "perspective(1000px)",
                }}
                onMouseEnter={(e) => {
                  setIsHovered(true)
                  // Hover color - brighter yellow
                  e.currentTarget.style.border = "2px solid #fffca8"
                  e.currentTarget.style.boxShadow = "0 0 40px rgba(255, 252, 168, 0.8), 0 0 80px rgba(255, 252, 168, 0.5), inset 0 0 30px rgba(255, 252, 168, 0.3)"
                  e.currentTarget.style.textShadow = "0 0 15px rgba(255, 252, 168, 1), 0 2px 4px rgba(0, 0, 0, 0.8)"
                  e.currentTarget.style.color = "#fffca8"
                }}
                onMouseLeave={(e) => {
                  setIsHovered(false)
                  // Reset to original color #f6f343
                  e.currentTarget.style.border = "2px solid #f6f343"
                  e.currentTarget.style.boxShadow = "0 0 30px rgba(246, 243, 67, 0.6), 0 0 60px rgba(246, 243, 67, 0.3), inset 0 0 20px rgba(246, 243, 67, 0.2)"
                  e.currentTarget.style.textShadow = "0 0 10px rgba(246, 243, 67, 0.8), 0 2px 4px rgba(0, 0, 0, 0.8)"
                  e.currentTarget.style.color = "#f6f343"
                }}
                disabled={!ready || isLoading || rebinding || secondsLeft > 0}
                onMouseMove={(e) => {
                  if (isHovered && !isLoading) {
                    const rect = e.currentTarget.getBoundingClientRect()
                    const x = ((e.clientX - rect.left) / rect.width) * 100
                    const y = ((e.clientY - rect.top) / rect.height) * 100
                    // Hover effect with brighter yellow
                    e.currentTarget.style.background = `radial-gradient(circle at ${x}% ${y}%, rgba(255, 252, 168, 0.3) 0%, rgba(246, 243, 67, 0.2) 50%, rgba(249, 247, 90, 0.2) 100%)`
                  }
                }}
            >
              <span className="relative z-10" aria-live="polite">
                {rebinding ? (platform === "windows" ? '等待控制台输入…' : '等待绑定…') : !ready ? (error ? '请重试' : '正在加载登录程序…') : isLoading ? 'Loading...' : 'Enter'}
              </span>
              {isHovered && !isLoading && (
                <div 
                  className="absolute inset-0"
                  style={{
                    background: "linear-gradient(90deg, transparent 0%, rgba(255, 255, 255, 0.3) 50%, transparent 100%)",
                    animation: "shimmer 2s infinite",
                  }}
                />
              )}
            </Button>
          </form>

          <p className="pt-6 text-center text-sm font-semibold text-amber-200 drop-shadow-md">
            忘记登录密码请联系管理员重置，并准备好 K_user 密钥。
          </p>
        </div>
        {desktop && updatePhase && <UpdateDialog phase={updatePhase} platform={platform} />}
      </div>
  )
}
