// 表情(meme,0126):像 GG 那样点一下,表情在自己座位上弹出来几秒,全桌都看得到。
//
// 服务器只转发表情 id(小写字母 / 数字 / - / _,最多 32 个字符),怎么画全在这里。
// 加自定义 meme:把图(png / gif / webp / svg 都行,方形最好)放进 public/memes/,
// 再在下面 MEMES 里加一行,例如:
//   { id: "yang-laugh", label: "杨哥笑", src: "/memes/yang-laugh.gif" },
// 有 src 就显示图片,没有就显示 emoji。anim 不写默认 "pop"。

export type MemeAnim = "pop" | "shake" | "bounce" | "spin" | "float" | "pulse"

export interface Meme {
  id: string
  label: string
  emoji?: string
  src?: string
  anim?: MemeAnim
}

export const MEMES: Meme[] = [
  { id: "angry", label: "生气", emoji: "😡", anim: "shake" },
  { id: "laugh", label: "大笑", emoji: "😂", anim: "bounce" },
  { id: "cry", label: "哭了", emoji: "😭", anim: "bounce" },
  { id: "cool", label: "稳", emoji: "😎", anim: "pop" },
  { id: "think", label: "想想", emoji: "🤔", anim: "float" },
  { id: "shock", label: "震惊", emoji: "😱", anim: "shake" },
  { id: "sleep", label: "快点", emoji: "😴", anim: "float" },
  { id: "clap", label: "nh", emoji: "👏", anim: "pulse" },
  { id: "gg", label: "GG", emoji: "🤝", anim: "pop" },
  { id: "fish", label: "鱼", emoji: "🐟", anim: "spin" },
  { id: "money", label: "发财", emoji: "💰", anim: "bounce" },
  { id: "fire", label: "手热", emoji: "🔥", anim: "pulse" },
]

const BY_ID = new Map(MEMES.map((m) => [m.id, m]))

/** 按 id 找表情;别人用了你这边没有的 id(比如对方前端更新了),给个兜底,不至于什么都不显示。 */
export function memeById(id: string): Meme {
  return BY_ID.get(id) ?? { id, label: id, emoji: "💬", anim: "pop" }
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
