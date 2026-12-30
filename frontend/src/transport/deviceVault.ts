import type { EncryptedKey, VaultJob } from '../crypto/deviceVault'

export class VaultUnavailable extends Error {}

// 一次任务一个 Worker。派生密钥和 WASM 内存随线程释放，不阻塞界面。
async function run(job: VaultJob): Promise<EncryptedKey | string> {
  if (typeof Worker === 'undefined') {
    return (await import('../crypto/deviceVault')).processVaultJob(job)
  }
  let worker: Worker
  try { worker = new Worker(new URL('./deviceVault.worker.ts', import.meta.url)) }
  catch { throw new VaultUnavailable() }
  let timer: ReturnType<typeof setTimeout> | undefined
  try {
    return await new Promise<EncryptedKey | string>((resolve, reject) => {
      const fail = () => reject(new VaultUnavailable())
      timer = setTimeout(fail, 30_000)
      worker.onerror = event => { event.preventDefault(); fail() }
      worker.onmessageerror = fail
      worker.onmessage = ({ data }) => data == null ? reject(new Error('invalid device key')) : resolve(data)
      worker.postMessage(job)
    })
  } finally {
    clearTimeout(timer)
    worker.terminate()
  }
}

export async function sealKey(name: string, password: string, key: string): Promise<EncryptedKey> {
  const result = await run({ origin: window.location.origin, name, password, key })
  if (typeof result === 'string') throw new Error('invalid sealing result')
  return result
}

export async function openKey(name: string, password: string, box: EncryptedKey): Promise<string> {
  const result = await run({ origin: window.location.origin, name, password, box })
  if (typeof result !== 'string' || !/^[a-f0-9]{32}$/.test(result)) throw new Error('invalid opening result')
  return result
}
