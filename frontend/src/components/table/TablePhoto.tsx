// 大厅预览用的牌桌图(0128):房间图只露出牌桌盒子那一块(ROOM.box),四边渐隐,后面垫一层模糊光晕。
// 牌桌页用的是 TableScene(整间屋子铺满)。两边座位点位一样。
import Image from "next/image"
import room from "@/pics/table-room.jpg"
import { ROOM_IN_BOX } from "@/components/table/roomGeometry"
import { cn } from "@/lib/utils"

const FADE =
  "linear-gradient(to right, transparent 0%, #000 5%, #000 95%, transparent 100%), linear-gradient(to bottom, transparent 0%, #000 5%, #000 90%, transparent 100%)"

export default function TablePhoto({ dim = 0.2, sizes = "100vw", className }: { dim?: number; sizes?: string; className?: string }) {
  return (
    <>
      <div aria-hidden className="pointer-events-none absolute -inset-x-[6%] -inset-y-[8%] -z-10 overflow-hidden opacity-45 blur-3xl">
        <Image src={room} alt="" fill sizes="40vw" className="object-cover" />
      </div>
      <div
        className={cn("pointer-events-none absolute inset-0 overflow-hidden", className)}
        style={{ maskImage: FADE, WebkitMaskImage: FADE, maskComposite: "intersect", WebkitMaskComposite: "source-in" }}
      >
        <div className="absolute" style={ROOM_IN_BOX}>
          <Image src={room} alt="Poker table" fill priority quality={90} sizes={sizes} className="object-fill" />
        </div>
        {dim > 0 && <div className="absolute inset-0 bg-black" style={{ opacity: dim }} />}
      </div>
    </>
  )
}
