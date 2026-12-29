export const MAX_GRANT = 1_000_000

export function grantCapacity(holder: { points: number }, limit: number): number {
  return Math.max(0, Math.min(MAX_GRANT, limit - holder.points))
}

/** 金额只接受正整数，保留原输入供用户自行更正。 */
export function chipAmount(text: string, maximum: number): number | null {
  const value = Number(text)
  return /^[0-9]+$/.test(text) && Number.isSafeInteger(value) && value > 0 && value <= maximum ? value : null
}

export function validReference(value: string): boolean {
  const length = Array.from(value.trim()).length
  return length > 0 && length <= 100
}
