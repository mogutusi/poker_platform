// 牌桌背景(0127):照片往外延伸过的版本(game-table-wide.jpg,脚本见 scripts/extend-table-photo.py),
// 铺满整个牌桌栏——桌子左右和操作区底下都是同一间屋子的地板,不再是一块照片悬在黑底上。
//
// 摆法:这一层里放一个和牌桌盒子同尺寸、同位置的「影子盒子」,宽照片按像素对齐到它上面,
// 所以盒子里看到的正好是原照片裁过的那一段(PHOTO_CROP),座位点位不变。
import Image from "next/image"
import wideTable from "@/pics/game-table-wide.jpg"
import { PHOTO_CROP, TABLE_ASPECT } from "@/components/tableSeats"

// 原照片 1536×1024,在宽照片里左右各补 640、底下补 384(与脚本一致)
const W = 1536
const H = 1024
const OX = 640
const WIDE_W = W + 2 * OX
const WIDE_H = H + 384
const BOX_H = H * (PHOTO_CROP.bottom - PHOTO_CROP.top)

const EDGE_FADE =
  "linear-gradient(to right, transparent 0, #000 56px, #000 calc(100% - 56px), transparent 100%), linear-gradient(to bottom, #000 0, #000 calc(100% - 32px), transparent 100%)"

/** boxWidth:牌桌盒子的 CSS 宽度(和盒子用同一个表达式,影子盒子才跟它一样大)。 */
export default function TableScene({ boxWidth, dim = 0.2 }: { boxWidth: string; dim?: number }) {
  return (
    <div
      aria-hidden
      className="pointer-events-none absolute inset-0 -z-10 overflow-hidden"
      style={{ maskImage: EDGE_FADE, WebkitMaskImage: EDGE_FADE, maskComposite: "intersect", WebkitMaskComposite: "source-in" }}
    >
      <div className="absolute left-1/2 top-0 -translate-x-1/2" style={{ width: boxWidth, aspectRatio: TABLE_ASPECT.toFixed(4) }}>
        <div
          className="absolute"
          style={{
            left: `${(-OX / W) * 100}%`,
            width: `${(WIDE_W / W) * 100}%`,
            top: `${((-H * PHOTO_CROP.top) / BOX_H) * 100}%`,
            height: `${(WIDE_H / BOX_H) * 100}%`,
          }}
        >
          <Image src={wideTable} alt="" fill priority quality={90} sizes="100vw" className="object-fill" />
          {dim > 0 && <div className="absolute inset-0 bg-black" style={{ opacity: dim }} />}
        </div>
      </div>
    </div>
  )
}
