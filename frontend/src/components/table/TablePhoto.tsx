// 牌桌照片(0127):牌桌页和大厅预览共用。
// - 只显示照片的 PHOTO_CROP 那一段(去掉顶上的酒架、底下的地板),盒子比例 = TABLE_ASPECT,座位点位按这个盒子算
// - 四边渐隐,后面再垫一层放大模糊的同一张照片当光晕,照片就融进页面背景,不再是一块硬边方块
import Image from "next/image"
import gamingTableBg from "@/pics/game-table.jpg"
import { PHOTO_CROP } from "@/components/tableSeats"
import { cn } from "@/lib/utils"

const SPAN = PHOTO_CROP.bottom - PHOTO_CROP.top
const FADE =
  "linear-gradient(to right, transparent 0%, #000 5%, #000 95%, transparent 100%), linear-gradient(to bottom, transparent 0%, #000 5%, #000 90%, transparent 100%)"

export default function TablePhoto({ dim = 0.2, sizes = "100vw", className }: { dim?: number; sizes?: string; className?: string }) {
  const photoStyle = { top: `${(-PHOTO_CROP.top / SPAN) * 100}%`, height: `${(1 / SPAN) * 100}%` }
  return (
    <>
      {/* 光晕:同一张照片放大、模糊、压暗,垫在后面,照片的渐隐边就融进去 */}
      <div aria-hidden className="pointer-events-none absolute -inset-x-[6%] -inset-y-[8%] -z-10 overflow-hidden opacity-45 blur-3xl">
        <Image src={gamingTableBg} alt="" fill sizes="40vw" className="object-cover" />
      </div>
      <div
        className={cn("pointer-events-none absolute inset-0 overflow-hidden", className)}
        style={{ maskImage: FADE, WebkitMaskImage: FADE, maskComposite: "intersect", WebkitMaskComposite: "source-in" }}
      >
        <div className="absolute inset-x-0" style={photoStyle}>
          <Image src={gamingTableBg} alt="Gaming table" fill priority quality={90} sizes={sizes} className="object-cover" />
        </div>
        {dim > 0 && <div className="absolute inset-0 bg-black" style={{ opacity: dim }} />}
      </div>
    </>
  )
}
