export const NEW_PASSWORD_HINT = '新密码需为 9–64 个字符，至少包含一个英文字母和一个数字（0–9）。'

/** 按 Unicode 码点计数，保持与服务端 len 一致。旧密码和登录表单不受新规则限制。 */
export function validNewPassword(value: string): boolean {
  const length = Array.from(value).length
  return length >= 9 && length <= 64 && /[a-zA-Z]/.test(value) && /[0-9]/.test(value)
}
