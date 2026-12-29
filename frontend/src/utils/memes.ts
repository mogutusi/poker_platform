// 表情(meme,0126):像 GG 那样点一下,表情在自己座位上弹出来几秒,全桌都看得到。
//
// 牌桌只转发表情 id。原有 21 个内置表情按本地清单显示，共享表情按 id 读取。
// 0128:现在这一套是 Yang 的表情包(原图在「表情包_PNG和GIF」,缩到 200px 以内转成了 webp)。
// 加新的:把图(png / gif / webp 都行)放进 public/memes/,再在下面 MEMES 里加一行,例如:
//   { id: "yang-laugh", label: "杨哥笑", src: "/memes/yang-laugh.gif" },
// id 只能小写字母 / 数字 / - / _(服务器只认这种);label 是显示的名字。
// sticker: true = 透明底的贴纸(不加圆角底框);不写就当方图,画成圆角卡片。
// 有 src 就显示图片,没有就显示 emoji。anim 不写默认 "pop"。

import { isEmote, type MediaLibrary } from "@/transport/media"

export type MemeAnim = "pop" | "shake" | "bounce" | "spin" | "float" | "pulse"

export interface Meme {
  id: string
  label: string
  emoji?: string
  src?: string
  /** 透明底贴纸:不加圆角底框 */
  sticker?: boolean
  anim?: MemeAnim
}

export const MEMES: Meme[] = [
  { id: "67", label: "67", src: "/memes/67.webp" },
  { id: "e", label: "e", src: "/memes/e.webp" },
  { id: "e-le", label: "e了", src: "/memes/e-le.webp" },
  { id: "e-wu", label: "e无", src: "/memes/e-wu.webp" },
  { id: "giggity", label: "giggity", src: "/memes/giggity.webp" },
  { id: "good-boi", label: "good boi", src: "/memes/good-boi.webp" },
  { id: "poker-face", label: "poker face", src: "/memes/poker-face.webp" },
  { id: "siu", label: "siu", src: "/memes/siu.webp" },
  { id: "buhaoyisi", label: "不好意思欸", src: "/memes/buhaoyisi.webp" },
  { id: "shenme-jibadan", label: "什么几把蛋啊", src: "/memes/shenme-jibadan.webp" },
  { id: "keai", label: "可爱", src: "/memes/keai.webp", sticker: true },
  { id: "chaoxiao", label: "嘲笑", src: "/memes/chaoxiao.webp" },
  { id: "deyi", label: "得意", src: "/memes/deyi.webp" },
  { id: "nule", label: "怒了", src: "/memes/nule.webp" },
  { id: "womeiku", label: "我没哭", src: "/memes/womeiku.webp" },
  { id: "qiu", label: "求！", src: "/memes/qiu.webp" },
  { id: "meibengzhu", label: "没绷住", src: "/memes/meibengzhu.webp", sticker: true },
  { id: "kuangxiao", label: "狂笑", src: "/memes/kuangxiao.webp" },
  { id: "xiula", label: "秀啦", src: "/memes/xiula.webp", sticker: true },
  { id: "geiwogun", label: "给我滚", src: "/memes/geiwogun.webp", sticker: true },
  { id: "hangdaowole", label: "航到我了", src: "/memes/hangdaowole.webp" },
]

const BY_ID = new Map(MEMES.map((m) => [m.id, m]))

/** 按 id 找表情;别人用了你这边没有的 id(比如对方前端更新了),给个兜底,不至于什么都不显示。 */
export function memeById(id: string): Meme {
  return BY_ID.get(id) ?? { id, label: isEmote(id) ? "共享表情 " + id.slice(-5) : "表情", emoji: "💬", anim: "pop" }
}

export const MEME_TABS = ["全部", "收藏", "我的上传"] as const
export type MemeTab = typeof MEME_TABS[number]

export function libraryMemes(library: MediaLibrary | undefined, tab: MemeTab): Meme[] {
  const uploads = library?.emotes.filter(m => isEmote(m.id)) ?? []
  if (tab === "我的上传") return uploads.filter(m => m.mine).map(m => memeById(m.id))
  if (tab === "收藏") {
    const available = new Set([...MEMES, ...uploads].map(m => m.id))
    return library?.favorites.filter(id => available.has(id)).map(memeById) ?? []
  }
  return [...uploads.map(m => memeById(m.id)), ...MEMES]
}

const HIDE_KEY = "poker.hideMemes"

/** 「屏蔽表情」:只影响自己这台浏览器,看不到别人的表情(自己的照样能发)。 */
export function memesHidden(): boolean {
  try {
    return localStorage.getItem(HIDE_KEY) === "1"
  } catch {
    return false
  }
}

export function setMemesHidden(v: boolean): void {
  try {
    localStorage.setItem(HIDE_KEY, v ? "1" : "0")
  } catch {
    /* 存不了就只在这次有效 */
  }
}
