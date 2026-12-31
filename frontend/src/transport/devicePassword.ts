import { SAVE_WARNING, stagePasswordChange } from './device'
import { desktop, desktopRuntime } from './desktop'
import { changePassword, RestError } from './rest'
import { getSession, requireSession } from './session'

export async function changeDevicePassword(
  name: string, oldPassword: string, newPassword: string,
): Promise<{ deviceWarning?: string }> {
  const session = requireSession()
  if (desktop) {
    const reply = await changePassword(oldPassword, newPassword)
    if (reply.status !== 'ok') throw new Error('password change unconfirmed')
    // 服务端已改密，重封失败只能提示重新绑定，不能把改密显示成失败。
    try {
      const { Call } = await desktopRuntime()
      if (getSession() === session && await Call.ByName<boolean>('main.Client.Rewrap', oldPassword, newPassword)) {
        return {}
      }
    } catch { /* 用户可以重新绑定同一把密钥 */ }
    return { deviceWarning: '启动器未能保存新密码对应的密钥。请在登录页选择「换账号或密钥」，按提示重新绑定。' }
  }
  let finish: Awaited<ReturnType<typeof stagePasswordChange>>
  let deviceWarning: string | undefined
  try {
    finish = await stagePasswordChange(name, oldPassword, newPassword)
  } catch {
    // 本机存储被禁用或密钥无法解锁，不能妨碍玩家更改服务器密码。
    deviceWarning = SAVE_WARNING
  }
  const settle = (accepted: boolean) => {
    try { finish?.(accepted) } catch { deviceWarning = SAVE_WARNING }
  }
  if (getSession() !== session) {
    settle(false)
    throw new Error('session changed')
  }
  try {
    const reply = await changePassword(oldPassword, newPassword)
    if (reply.status !== 'ok') throw new Error('password change unconfirmed')
  } catch (err) {
    // 只有明确拒绝才回滚。网络中断或响应校验失败时，下次登录用服务器认可的密码收敛。
    if (err instanceof RestError && [400, 401, 403, 409].includes(err.status)) settle(false)
    throw err
  }
  settle(true)
  return { deviceWarning }
}
