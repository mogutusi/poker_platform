import { ROOM } from "@/components/tableSeats"

/** Where the whole room picture goes, as % of the table box (the box shows ROOM.box). */
export const ROOM_IN_BOX = {
  left: `${(-ROOM.box.x / ROOM.box.w) * 100}%`,
  top: `${(-ROOM.box.y / ROOM.box.h) * 100}%`,
  width: `${(ROOM.w / ROOM.box.w) * 100}%`,
  height: `${(ROOM.h / ROOM.box.h) * 100}%`,
} as const
