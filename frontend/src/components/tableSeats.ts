// Seat spots on the table room picture (table-room.jpg), shared by the table page and the lobby preview
// so a player sitting at seat N shows up on the same side of the table in both places.
//
// 0128: the background is a whole room (1774×887). The table box is the part of it with the table and
// its 9 chairs (ROOM.box); the rest of the room is drawn around the box (TableScene). The bottom of the
// box cuts through the three bottom chairs, because the action dock sits right under the table there.
// Every value below is % of that box. Top/side seats sit on their chairs; the bottom row (5, 6, 7)
// sits on the chair backs. Seat numbers are 1-based (= server seat_position + 1).

/** The room picture and the table box inside it, in picture pixels. */
export const ROOM = { w: 1774, h: 887, box: { x: 330, y: 115, w: 1110, h: 650 } } as const
export const TABLE_ASPECT = ROOM.box.w / ROOM.box.h

export const TABLE_SEAT_SPOTS: Record<number, { left: number; top: number }> = {
  1: { left: 26, top: 14.5 },
  2: { left: 50.2, top: 11.5 },
  3: { left: 74, top: 15 },
  4: { left: 91, top: 49 },
  5: { left: 75.5, top: 87 },
  6: { left: 50.2, top: 87 },
  7: { left: 23.5, top: 87 },
  8: { left: 9.5, top: 66 },
  9: { left: 12, top: 33 },
}

// 竖屏的长边在两侧。保留顺时针座次、下方的本人和中间的公共牌空间。
export const PORTRAIT_SEAT_SPOTS: typeof TABLE_SEAT_SPOTS = {
  1: { left: 36.5, top: 9 },
  2: { left: 63.5, top: 9 },
  3: { left: 86, top: 27 },
  4: { left: 86, top: 49 },
  5: { left: 86, top: 71 },
  6: { left: 50, top: 91 },
  7: { left: 14, top: 71 },
  8: { left: 14, top: 49 },
  9: { left: 14, top: 27 },
}

/** Bottom-row seats draw their hole cards above the name plate (toward the table), not below. */
export function cardsAbove(spot: { top: number }): boolean {
  return spot.top > 75
}

/**
 * Direction of seat N from the table centre, in radians (screen coordinates, y down), measured on
 * the table box. The lobby's oval preview places its seats along these same directions.
 */
export function seatAngle(seatNumber: number): number {
  const spot = TABLE_SEAT_SPOTS[seatNumber]
  if (!spot) return -Math.PI / 2
  return Math.atan2(spot.top - 50, (spot.left - 50) * TABLE_ASPECT)
}
