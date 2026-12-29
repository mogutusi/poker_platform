"use client"

import { Fragment, useEffect, useSyncExternalStore, type ReactNode } from "react"
import { useRouter } from "next/navigation"
import { getSession, subscribeSession } from "@/transport/session"

/** 注销时立即卸载，重新登录时按会话重建，避免复用上个账号的页面状态。 */
export default function SessionView({ children }: { children: ReactNode }) {
  const router = useRouter()
  const sid = useSyncExternalStore(subscribeSession, () => getSession()?.sessionId ?? null, () => null)

  useEffect(() => {
    // 直接打开受保护的页面时没有内存会话。已登录后失效由 WS 或续期处理并传递具体原因。
    if (!getSession()) router.replace("/")
  }, [router])

  return sid ? <Fragment key={sid}>{children}</Fragment> : null
}
