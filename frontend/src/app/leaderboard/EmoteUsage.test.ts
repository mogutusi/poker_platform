import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { expect, it, vi } from "vitest"
import { EmoteCounts, usagePage } from "./EmoteUsage"

const shared = "m_0123456789abcdef01234567"
vi.mock("@/store/useMedia", () => ({
  useMediaLibrary: () => ({ library: { emotes: [{ id: shared }] } }),
  useMediaImage: (id?: string) => id ? "blob:shared-image" : null,
}))

it("按次数显示最高并列，内置和上传表情共用图片组件，失效后保留次数", () => {
  const html = renderToStaticMarkup(createElement(EmoteCounts, { entries: [
    { emote: "kuangxiao", count: 8 }, { emote: shared, count: 8 },
    { emote: "m_ffffffffffffffffffffffff", count: 8 }, { emote: "keai", count: 1 },
  ] }))
  expect(html).toContain("3 款并列第一")
  expect(html).toContain("/memes/kuangxiao.webp")
  expect(html).toContain("狂笑")
  expect(html.match(/src="blob:shared-image"/g)).toHaveLength(1)
  expect(html).toContain("表情已失效")
  expect(html).toContain("查看全部 4 款")
  expect(html).not.toContain("/memes/keai.webp")
})

it("并列再多也只预览三张，展开后逐页可查看每款表情和次数", () => {
  const entries = Array.from({ length: 13 }, (_, i) => ({ emote: String(i), count: i < 8 ? 9 : 1 }))
  const preview = usagePage(entries, null)
  expect(preview.tied).toBe(8)
  expect(preview.visible).toEqual(entries.slice(0, 3))
  expect(preview.pages).toBe(3)
  expect([0, 1, 2].flatMap(page => usagePage(entries, page).visible)).toEqual(entries)
})

it("空记录有提示，只有一款时不提供无效的展开按钮", () => {
  const html = renderToStaticMarkup(createElement(EmoteCounts, { entries: [] }))
  expect(html).toContain("暂无表情使用记录")
  expect(usagePage([{ emote: "67", count: 1 }], null).expandable).toBe(false)
})
