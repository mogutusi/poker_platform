// 本机记录 v3。参数由版本固定，绝不按浏览器存储中的数字分配内存。
import { argon2id } from 'hash-wasm'
import { sm4 } from 'sm-crypto-v2'
import { bytesToHex, hexToBytes, utf8ToBytes } from './index'

export type EncryptedKey = { salt: string; nonce: string; ciphertext: string; tag: string }
export type VaultJob = { origin: string; name: string; password: string } & (
  | { key: string }
  | { box: EncryptedKey }
)

function decode(hex: string, bytes: number) {
  if (typeof hex !== 'string' || hex.length !== 2 * bytes || !/^[a-f0-9]+$/.test(hex)) {
    throw new Error('invalid device key format')
  }
  return hexToBytes(hex)
}

export async function processVaultJob(job: VaultJob): Promise<EncryptedKey | string> {
  const box = 'box' in job ? job.box : undefined
  const salt = box ? decode(box.salt, 16) : crypto.getRandomValues(new Uint8Array(16))
  const iv = box ? decode(box.nonce, 12) : crypto.getRandomValues(new Uint8Array(12))
  const options = {
    mode: 'gcm', output: 'array', padding: 'none', iv,
    associatedData: utf8ToBytes(JSON.stringify(['poker.k_user.v3', job.origin, job.name])),
  } as const
  const tag = box ? decode(box.tag, 16) : undefined
  const input = 'box' in job ? decode(job.box.ciphertext, 16) : decode(job.key, 16)
  const password = utf8ToBytes(job.password)
  let local: Uint8Array | undefined
  try {
    local = await argon2id({
      password, salt, memorySize: 32768, iterations: 3, parallelism: 1,
      hashLength: 16, outputType: 'binary',
    })
    if (tag) {
      const key = sm4.decrypt(input, local, { ...options, tag })
      try { return bytesToHex(key) } finally { key.fill(0) }
    }
    const encrypted = sm4.encrypt(input, local, options)
    return {
      salt: bytesToHex(salt), nonce: bytesToHex(iv),
      ciphertext: bytesToHex(encrypted.output), tag: bytesToHex(encrypted.tag),
    }
  } finally {
    password.fill(0)
    input.fill(0)
    local?.fill(0)
  }
}
