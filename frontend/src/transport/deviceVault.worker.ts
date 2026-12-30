import { processVaultJob, type VaultJob } from '../crypto/deviceVault'

self.onmessage = async (event: MessageEvent<VaultJob>) => {
  try { self.postMessage(await processVaultJob(event.data)) }
  catch { self.postMessage(null) }
}
