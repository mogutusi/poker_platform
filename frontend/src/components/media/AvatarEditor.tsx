"use client"

import { useState } from "react"
import Avatar from "@/components/Avatar"
import { Button } from "@/components/ui/button"
import { useMediaActions, useMediaLibrary } from "@/store/useMedia"
import { clearAvatar } from "@/transport/media"
import { sizeLabel } from "@/utils/mediaImage"
import MediaUpload from "./MediaUpload"

export default function AvatarEditor({ nickname }: { nickname: string }) {
  const { library, failed, refresh } = useMediaLibrary()
  const [confirm, setConfirm] = useState(false)
  const actions = useMediaActions()
  return (
    <div className="mb-4 flex flex-wrap items-center gap-4">
      <Avatar name={nickname} size={72} className="size-[72px] ring-2 ring-primary/40 rounded-full" />
      <div className="min-w-0 flex-1 space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          {library && <MediaUpload kind="avatar" limits={library.limits} actions={actions} label={library?.avatar ? "更换头像" : "上传头像"}
            onSaved={() => setConfirm(false)} />}
          {library?.avatar && (
            <Button size="sm" variant="ghost" type="button" data-testid="avatar-delete" disabled={actions.busy}
              className="text-rose-200" onClick={async () => {
                if (!confirm) return setConfirm(true)
                await actions.run(clearAvatar, "已恢复默认头像。")
                setConfirm(false)
              }}>{confirm ? "确认删除头像" : "删除头像"}</Button>
          )}
          {confirm && <Button size="sm" variant="ghost" type="button" onClick={() => setConfirm(false)}>取消</Button>}
        </div>
        <p className="text-xs leading-relaxed text-muted-foreground">支持{library && " " + sizeLabel(library.limits.max_source_bytes) + " 以内的"}静态 JPG、PNG 和 WebP。头像将居中裁剪为正方形，其他玩家可见。</p>
        {failed && <button type="button" className="text-xs text-amber-200" onClick={() => void refresh?.()}>头像读取失败，点击重试</button>}
        {actions.message && <p role="status" className="text-xs text-amber-100">{actions.message}</p>}
      </div>
    </div>
  )
}
