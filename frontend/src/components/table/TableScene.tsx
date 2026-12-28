// 牌桌背景(0128):整间屋子(table-room.jpg)铺满牌桌栏——窗、门、台灯、地毯都在桌子周围。
//
// 摆法:这一层里放一个和牌桌盒子同尺寸、同位置的「影子盒子」,房间图按 ROOM.box 对齐到它上面,
// 所以盒子里正好是牌桌和 9 把椅子,座位点位(TABLE_SEAT_SPOTS)对得上。
import Image from "next/image"
import room from "@/pics/table-room.jpg"
import { TABLE_ASPECT } from "@/components/tableSeats"
import { ROOM_IN_BOX } from "@/components/table/roomGeometry"

// 这一栏的四边渐隐(屋子比栏宽时被裁的地方不留硬边)
const COLUMN_FADE =
  "linear-gradient(to right, transparent 0, #000 56px, #000 calc(100% - 56px), transparent 100%), linear-gradient(to bottom, transparent 0, #000 20px, #000 calc(100% - 32px), transparent 100%)"
// 图自己的四边渐隐(栏比屋子大时,图的边也不留硬边)
const PICTURE_FADE =
  "linear-gradient(to right, transparent 0%, #000 4%, #000 96%, transparent 100%), linear-gradient(to bottom, #000 0%, #000 90%, transparent 100%)"

/** boxWidth:牌桌盒子的 CSS 宽度(和盒子用同一个表达式,影子盒子才跟它一样大)。 */
export default function TableScene({ boxWidth, dim = 0.15 }: { boxWidth: string; dim?: number }) {
  return (
    <div
      aria-hidden
      className="pointer-events-none absolute inset-0 -z-10 overflow-hidden"
      style={{ maskImage: COLUMN_FADE, WebkitMaskImage: COLUMN_FADE, maskComposite: "intersect", WebkitMaskComposite: "source-in" }}
    >
      <div className="absolute left-1/2 top-0 -translate-x-1/2" style={{ width: boxWidth, aspectRatio: TABLE_ASPECT.toFixed(4) }}>
        <div
          className="absolute"
          style={{ ...ROOM_IN_BOX, maskImage: PICTURE_FADE, WebkitMaskImage: PICTURE_FADE, maskComposite: "intersect", WebkitMaskComposite: "source-in" }}
        >
          <Image src={room} alt="" fill priority quality={90} sizes="100vw" className="object-fill" />
          {dim > 0 && <div className="absolute inset-0 bg-black" style={{ opacity: dim }} />}
        </div>
      </div>
    </div>
  )
}
