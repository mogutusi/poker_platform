"use client"

import { useEffect, useRef, useState } from "react"
import { desktopRestart, type ClientPlatform } from "@/transport/desktop"

export type UpdatePhase = "updating" | "restart"

export function UpdateDialog({ phase, platform = "windows" }: { phase: UpdatePhase; platform?: ClientPlatform }) {
  const android = platform === "android"
  const dialog = useRef<HTMLDialogElement>(null)
  const confirm = useRef<HTMLButtonElement>(null)
  const requested = useRef(false)
  const [state, setState] = useState<"ready" | "restarting" | "installer" | "failed">("ready")

  useEffect(() => {
    const modal = dialog.current!
    modal.showModal()
    // 登录时按住回车键也不应直接确认重启。
    modal.querySelector("h2")?.focus()
    return () => modal.close()
  }, [])

  useEffect(() => {
    if (state === "failed") confirm.current?.focus()
  }, [state])

  async function restart() {
    if (phase !== "restart" || requested.current) return
    requested.current = true
    setState("restarting")
    try {
      if (await desktopRestart()) {
        if (android) {
          // Android 只确认系统安装器已打开。取消安装返回后仍要允许再次发起。
          requested.current = false
          setState("installer")
        }
        return
      }
    } catch { /* 只展示本地提示，不显示 IPC 异常内容。 */ }
    requested.current = false
    setState("failed")
  }

  return (
    <dialog ref={dialog} onCancel={event => event.preventDefault()}
      aria-labelledby="update-title" aria-describedby="update-details"
      className="m-auto w-[calc(100%-2rem)] max-w-md space-y-5 rounded-2xl border border-amber-400/60 bg-[#21150f] p-6 text-amber-50 shadow-2xl backdrop:bg-black/75 backdrop:backdrop-blur-sm">
      <h2 id="update-title" aria-live="polite" tabIndex={-1} className="text-xl font-bold text-amber-200 outline-none">
        {phase === "updating" ? "正在更新，请稍候" : "新版客户端已下载并通过校验"}
      </h2>
      <div id="update-details" className="space-y-2 text-sm leading-6">
        {phase === "updating" ? (
          <p>正在下载并校验更新文件。{platform === "windows" ? "请保持游戏窗口和控制台开启。" : "请勿关闭游戏。"}</p>
        ) : android ? (
          <>
            <p>确认后将打开系统安装界面。请按提示完成安装，再打开游戏并重新输入密码。</p>
            {state === "installer" && <p role="status">如果取消了安装，可再次点击下方按钮。</p>}
          </>
        ) : (
          <>
            <p>确认后，当前游戏窗口会关闭，随后自动打开新版游戏窗口。</p>
            <p>{platform === "windows" ? "请保持启动器控制台开启，并在新窗口重新输入密码。" : "请在新窗口重新输入密码。"}</p>
          </>
        )}
      </div>
      {state === "failed" && (
        <p role="alert" className="text-sm text-red-200">{android ? "未能打开系统安装界面，请重试。" : "未能重新打开游戏窗口，请重试。"}</p>
      )}
      {phase === "restart" && (
        <button ref={confirm} type="button" onClick={restart} disabled={state === "restarting"}
          className="w-full rounded-lg border border-yellow-200 bg-amber-300 px-4 py-3 font-bold text-amber-950 hover:bg-amber-200 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-amber-200 disabled:opacity-70">
          {android ? (state === "restarting" ? "正在打开安装界面…" : "确认并安装新版")
            : (state === "restarting" ? "正在重新打开游戏窗口…" : "确认并重新打开游戏窗口")}
        </button>
      )}
    </dialog>
  )
}
