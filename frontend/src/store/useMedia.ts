"use client"

import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { mediaError } from '@/transport/media'
import { mediaStore } from './media'

const empty = () => undefined
const subscribeNone = () => empty

export function useMediaLibrary() {
  const store = mediaStore()
  const state = useSyncExternalStore(store?.subscribe ?? subscribeNone, store?.snapshot ?? empty, empty)
  return { ...state, refresh: store?.refresh }
}

export function useMediaImage(id?: string | null) {
  const store = mediaStore()
  const [loaded, setLoaded] = useState<{ store: typeof store; id: string; src: string }>()
  useEffect(() => {
    if (!store || !id) return
    let alive = true
    void store.image(id).then(src => {
      if (alive) setLoaded({ store, id, src })
    }).catch(() => undefined)
    return () => { alive = false }
  }, [store, id])
  return loaded && loaded.store === store && loaded.id === id ? loaded.src : null
}

/** 每项操作完成后清单由服务端重新确认。 */
export function useMediaActions() {
  const store = mediaStore()
  const lock = useRef(false)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  async function run(action: () => Promise<unknown>, success: string) {
    if (lock.current || !store || store !== mediaStore()) return false
    lock.current = true
    setBusy(true)
    setMessage('')
    try {
      await action()
      await store.refresh(true)
      setMessage(store.snapshot().failed ? '操作已完成，请刷新查看最新状态。' : success)
      return true
    } catch (err) {
      setMessage(mediaError(err))
      return false
    } finally {
      lock.current = false
      setBusy(false)
    }
  }
  return { busy, message, run }
}
