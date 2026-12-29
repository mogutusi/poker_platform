"use client"

import { useEffect } from "react"
import { reportActivity } from "@/transport/activity"

/** 全站只监听一次真实输入。后台轮询、媒体加载、页面切换和 WS 重连均不会触发。 */
export default function SessionActivity() {
  useEffect(() => {
    function onInput(event: Event) {
      if (event instanceof KeyboardEvent && event.repeat) return
      void reportActivity(event, document.visibilityState, () => window.location.replace("/?reason=expired"))
    }
    const inputs = ["pointerdown", "keydown", "wheel", "input"] as const
    for (const type of inputs) window.addEventListener(type, onInput, { capture: true, passive: true })
    return () => {
      for (const type of inputs) window.removeEventListener(type, onInput, true)
    }
  }, [])
  return null
}
