// Seat spots on the table photo (game-table.jpg), shared by the table page and the lobby preview
// so a player sitting at seat N shows up on the same side of the table in both places.
//
// 0127: the table box is the photo itself, cropped (see TablePhoto): we drop the shelf strip at the
// top and the floor + lower halves of the three bottom chairs at the bottom, because the action dock
// sits right under the table there. So the box is TABLE_ASPECT wide, and every value below is % of
// that box. Top/side seats sit on their chairs; the bottom row (5, 6, 7) sits on the chair backs.
// Seat numbers are 1-based (= server seat_position + 1). Rooms are created with DEV_SEATS=9.

/** Part of the photo (fraction of its height) the table box shows. */
export const PHOTO_CROP = { top: 0.03, bottom: 0.86 } as const
/** Photo is 1536×1024. */
export const TABLE_ASPECT = 1536 / (1024 * (PHOTO_CROP.bottom - PHOTO_CROP.top))

export const TABLE_SEAT_SPOTS: Record<number, { left: number; top: number }> = {
  1: { left: 26.5, top: 11 },
  2: { left: 50, top: 8.5 },
  3: { left: 73.5, top: 11 },
  4: { left: 91.5, top: 47 },
  5: { left: 76, top: 87 },
  6: { left: 50.5, top: 87 },
  7: { left: 24, top: 87 },
  8: { left: 8.5, top: 69 },
  9: { left: 11, top: 29 },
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
