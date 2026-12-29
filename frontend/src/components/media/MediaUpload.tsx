"use client"

import { useState } from "react"
import { Upload } from "lucide-react"
import { Button } from "@/components/ui/button"
import { uploadMedia, type MediaKind, type MediaLimits } from "@/transport/media"
import { mediaAccept, prepareImage } from "@/utils/mediaImage"
import type { useMediaActions } from "@/store/useMedia"

export default function MediaUpload({
  kind, label, limits, actions, onSaved,
}: {
  kind: MediaKind
  label: string
  limits: MediaLimits
  actions: ReturnType<typeof useMediaActions>
  onSaved?: () => void
}) {
  const [preview, setPreview] = useState<Awaited<ReturnType<typeof prepareImage>>>()
  const [error, setError] = useState("")
  const [processing, setProcessing] = useState(false)
  const disabled = actions.busy || processing
  const avatar = kind === "avatar"
  async function select(file: File) {
    setPreview(undefined)
    setError("")
    setProcessing(true)
    try {
      setPreview(await prepareImage(file, kind, limits))
    } catch (e) {
      setError(e instanceof Error ? e.message : "图片处理失败，请换一张。")
    } finally {
      setProcessing(false)
    }
  }

  return (
    <div className="space-y-2">
      <label className="relative inline-flex cursor-pointer items-center gap-2 rounded-lg border border-primary/40 bg-primary/10 px-3 py-2 text-xs font-medium text-primary hover:bg-primary/20 focus-within:ring-2 focus-within:ring-primary">
        <Upload size={14} aria-hidden />{processing ? "正在处理…" : label}
        <input type="file" accept={mediaAccept(kind)} aria-label={label} data-testid={kind + "-input"} disabled={disabled}
          className="absolute inset-0 w-full cursor-pointer opacity-0"
          onChange={event => {
            const file = event.target.files?.[0]
            event.target.value = ""
            if (file) void select(file)
          }}
        />
      </label>
      {error && <p role="alert" className="text-xs text-rose-200">{error}</p>}
      {preview && (
        <div className="flex flex-wrap items-center gap-3 rounded-xl bg-black/30 p-2">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={preview.preview} alt="上传预览" width={64} height={64}
            className={avatar ? "size-16 rounded-full object-cover" : "size-16 rounded-lg object-contain"} />
          <Button type="button" size="sm" data-testid={kind + "-save"} disabled={disabled} onClick={async () => {
            const ok = await actions.run(() => uploadMedia(kind, preview.data), avatar ? "头像已更新。" : "已发布到公共表情库。")
            if (ok) { setPreview(undefined); onSaved?.() }
          }}>{avatar ? "保存头像" : "发布到公共库"}</Button>
          <Button type="button" size="sm" variant="ghost" disabled={disabled} onClick={() => setPreview(undefined)}>取消</Button>
        </div>
      )}
    </div>
  )
}
