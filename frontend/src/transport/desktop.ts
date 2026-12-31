// Next 在构建时确定入口。桌面端 IPC 不可用时不得回退到浏览器直连。
export const desktop = process.env.NEXT_PUBLIC_POKER_DESKTOP === '1'

type SocketNotice = { generation: string; frame?: string; code?: number }
type Runtime = {
  Call: { ByName<T>(name: string, ...args: unknown[]): Promise<T> }
  Events: {
    On(name: 'poker:ws', fn: (event: { data: SocketNotice }) => void): () => void
    On(name: 'poker:updating', fn: () => void): () => void
  }
}

export async function desktopRuntime(): Promise<Runtime> {
  if (!desktop) throw new Error('desktop runtime unavailable')
  const runtimePath = '/wails/runtime.js'
  return import(/* webpackIgnore: true */ /* @vite-ignore */ runtimePath)
}

export type ClientPlatform = 'windows' | 'darwin' | 'android'
export type DesktopProfile = {
  name: string
  saved: boolean
  pending?: boolean
  restartRequired?: boolean
  platform?: ClientPlatform
}

/** Rebind 通知原生客户端收集绑定信息。WebView 不读取个人密钥。 */
export async function desktopProfile(action: 'Profile' | 'Rebind' = 'Profile'): Promise<DesktopProfile> {
  const { Call } = await desktopRuntime()
  const profile = await Call.ByName<DesktopProfile>(action === 'Rebind' ? 'main.Client.Rebind' : 'main.Client.Profile')
  if (typeof profile?.name !== 'string' || !profile.name || typeof profile.saved !== 'boolean') {
    throw new Error('unbound account')
  }
  return profile
}

export async function desktopRestart(): Promise<boolean> {
  const { Call } = await desktopRuntime()
  return await Call.ByName<boolean>('main.Client.Restart') === true
}

export async function desktopPost(path: string, body: string, signal?: AbortSignal) {
  const { Call } = await desktopRuntime()
  signal?.throwIfAborted()
  const response = await Call.ByName<{ status: number; body: string }>('main.Client.Post', path, body)
  signal?.throwIfAborted()
  return new Response(response.body, { status: response.status })
}
