// Run after a production Next build. Hash local bytes only, without starting a server.
import { createHash, randomUUID } from 'node:crypto'
import { lstat, mkdir, readFile, readdir, rename, rm, writeFile } from 'node:fs/promises'
import { dirname, extname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { parseArgs } from 'node:util'

const script = fileURLToPath(import.meta.url)
const frontend = dirname(dirname(script))
const defaultOutput = resolve(frontend, '../integrity/login.json')
const resources = new Set([
  '.js', '.mjs', '.css', '.wasm', '.woff', '.woff2', '.ttf', '.otf', '.eot',
  '.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg', '.ico', '.avif',
  '.mp3', '.ogg', '.wav', '.m4a', '.mp4', '.webm', '.webmanifest',
])

function pathname(value) {
  // The Windows verifier uses the decoded URL path. Keep a single canonical spelling.
  if (typeof value !== 'string' || !value.startsWith('/') || /[\\?#%\x00-\x1f\x7f]/u.test(value) ||
      (value !== '/' && value.slice(1).split('/').some(s => !s || s === '.' || s === '..'))) {
    throw new Error('Invalid release path: ' + value)
  }
  return value
}

async function regular(file) {
  if (!(await lstat(file)).isFile()) throw new Error('Expected a regular file: ' + file)
  return readFile(file)
}

async function atomicWrite(file, bytes, mode) {
  const temp = file + '.' + randomUUID() + '.tmp'
  try {
    await writeFile(temp, bytes, { flag: 'wx', mode })
    await rename(temp, file)
  } finally {
    await rm(temp, { force: true })
  }
}

// Bind the login page to the other responses in their final manifest order.
// The login HTML itself is excluded to avoid a circular dependency. Its RSC stays in.
function resourceHash(build, entries) {
  const hash = createHash('sha256').update(`poker-resources-v1\n${build}\n`, 'utf8')
  for (const { type, path, size, sha256 } of entries) {
    hash.update(`${type}\t${path}\t${size}\t${sha256}\n`, 'utf8')
  }
  return hash.digest('hex')
}

function markedLogin(bytes, hash) {
  const head = bytes.indexOf('<head>')
  if (head < 0) throw new Error('Expected a <head> in login HTML')
  const start = head + '<head>'.length
  const marker = Buffer.from(`<meta name="poker-resources-sha256" content="${hash}">`, 'ascii')
  const count = bytes.toString('latin1').match(/poker-resources-sha256/gi)?.length ?? 0
  const current = bytes.subarray(start, start + marker.length)
  if (count > 1 || (count === 1 &&
      !/^<meta name="poker-resources-sha256" content="[0-9a-f]{64}">$/.test(current.toString('latin1')))) {
    throw new Error('Conflicting resource marker in login HTML')
  }
  if (count === 1 && current.equals(marker)) return bytes
  // Slice raw bytes rather than serializing HTML, preserving every byte outside the marker.
  return Buffer.concat([bytes.subarray(0, start), marker, bytes.subarray(start + count * marker.length)])
}

// After a previous next start, this Next release can serve a second copy in the
// namespaced route cache. A fresh build can have the metadata but no cache yet.
async function cachedLogin(app) {
  try {
    const meta = JSON.parse((await regular(join(app, 'index.meta'))).toString('utf8'))
    const key = meta.routeCache?.key
    if (!key) return
    if (!/^\/route-cache\/APP_PAGE\/[a-f0-9]{64}\/\$\/index$/.test(key)) {
      throw new Error('Unexpected login route-cache key')
    }
    let dir = dirname(app)
    for (const segment of key.split('/').slice(1, -1)) {
      dir = join(dir, segment)
      if (!(await lstat(dir)).isDirectory()) throw new Error('Invalid login route-cache directory')
    }
    const file = join(dir, 'index.html')
    return { file, bytes: await regular(file) }
  } catch (error) {
    if (error.code !== 'ENOENT') throw error
  }
}

async function prepareLogin(app, hash) {
  const file = join(app, 'index.html')
  const original = await regular(file)
  const updated = markedLogin(original, hash)
  const cached = await cachedLogin(app)
  if (cached && !markedLogin(cached.bytes, hash).equals(updated)) {
    throw new Error('Login route-cache differs from the production build')
  }
  if (updated !== original) await atomicWrite(file, updated, (await lstat(file)).mode)
  if (cached && !cached.bytes.equals(updated)) await atomicWrite(cached.file, updated, (await lstat(cached.file)).mode)
  return regular(file)
}

async function collect(directory, prefix, add) {
  for (const item of await readdir(directory, { withFileTypes: true })) {
    if (item.name.startsWith('.')) continue
    const path = pathname(prefix + '/' + item.name)
    const file = join(directory, item.name)
    if (item.isSymbolicLink()) throw new Error('Symlink in release tree: ' + path)
    if (item.isDirectory()) await collect(file, path, add)
    else if (resources.has(extname(item.name).toLowerCase())) await add(path, 'asset', file)
  }
}

function utc(value) {
  const date = new Date(value)
  if (typeof value !== 'string' || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,3})?Z$/.test(value) ||
      !Number.isFinite(date.getTime()) || date.toISOString().slice(0, 19) !== value.slice(0, 19)) {
    throw new Error('Use a valid UTC timestamp such as 2026-12-29T00:00:00Z')
  }
  return date
}

export async function generateManifest(directory = frontend, options = {}) {
  const issued = options['issued-at'] === undefined ? new Date() : utc(options['issued-at'])
  if (options['expires-at'] !== undefined && options['valid-days'] !== undefined) {
    throw new Error('Choose either --expires-at or --valid-days')
  }
  const days = Number(options['valid-days'] ?? 7)
  if (!Number.isSafeInteger(days) || days < 1) throw new Error('--valid-days requires a positive integer')
  const expires = options['expires-at'] === undefined
    ? new Date(issued.getTime() + days * 86400000) : utc(options['expires-at'])
  if (!(expires > issued)) throw new Error('Expiry must be later than issuance')

  const next = join(directory, '.next')
  const app = join(next, 'server/app')
  for (const folder of [next, join(next, 'server'), app]) {
    if (!(await lstat(folder)).isDirectory()) throw new Error('Expected a build directory: ' + folder)
  }
  const buildId = async () => (await regular(join(next, 'BUILD_ID'))).toString('utf8').trim()
  const build = await buildId()
  if (!/^[A-Za-z0-9_-]+$/.test(build)) throw new Error('Expected a production Next BUILD_ID')
  const prerender = JSON.parse((await regular(join(next, 'prerender-manifest.json'))).toString('utf8'))
  const entries = []
  const types = new Map()
  async function add(path, type, file) {
    const existing = types.get(path) ?? new Set()
    if (existing.has(type) || existing.has('asset') || (type === 'asset' && existing.size)) {
      throw new Error('Duplicate release entry: ' + path)
    }
    existing.add(type)
    types.set(path, existing)
    const bytes = await regular(file)
    entries.push({ path, size: bytes.length, sha256: createHash('sha256').update(bytes).digest('hex'), type })
  }

  for (const [raw, info] of Object.entries(prerender.routes)) {
    if (raw === '/_not-found' || info.initialStatus === 404) continue
    const path = pathname(decodeURIComponent(raw))
    if (info.initialRevalidateSeconds !== false || (info.initialStatus ?? 200) !== 200) {
      throw new Error('Expected a static route: ' + path)
    }
    if (info.dataRoute == null && resources.has(extname(path).toLowerCase())) {
      // App Router metadata such as favicon.ico and icon.png.
      await add(path, 'asset', join(app, path.slice(1) + '.body'))
      continue
    }
    const stem = path === '/' ? '/index' : path
    if (decodeURIComponent(info.dataRoute) !== stem + '.rsc') throw new Error('Unexpected RSC path: ' + path)
    if (path !== '/') await add(path, 'html', join(app, stem.slice(1) + '.html'))
    // RSC: 1 requests use the page URL. The .rsc suffix exists only on disk.
    await add(path, 'rsc', join(app, stem.slice(1) + '.rsc'))
  }
  if (!types.get('/')?.has('rsc')) throw new Error('No prerendered login page')
  await collect(join(next, 'static'), '/_next/static', add)
  if (!entries.some(e => e.path.startsWith('/_next/static/') && e.path.endsWith('.js'))) {
    throw new Error('No Next JavaScript found')
  }
  await collect(join(directory, 'public'), '', add)
  if (build !== await buildId()) throw new Error('The Next build changed while hashing')
  entries.sort((a, b) => a.path === b.path ? (a.type < b.type ? -1 : 1) : a.path < b.path ? -1 : 1)
  // "/" HTML always sorts first. Hash the actual file only after its marker is in place.
  const bytes = await prepareLogin(app, resourceHash(build, entries))
  entries.unshift({ path: '/', size: bytes.length, sha256: createHash('sha256').update(bytes).digest('hex'), type: 'html' })
  return { version: 1, build, issued_at: issued.toISOString(), expires_at: expires.toISOString(), entries }
}

async function run() {
  const { values } = parseArgs({ options: {
    'prepare-only': { type: 'boolean' },
    'issued-at': { type: 'string' }, 'valid-days': { type: 'string' }, 'expires-at': { type: 'string' },
    output: { type: 'string' }, help: { type: 'boolean', short: 'h' },
  } })
  if (values.help) {
    console.log('npm run integrity -- [--issued-at UTC] [--valid-days 7 | --expires-at UTC] [--prepare-only | --output ../integrity/login.json]')
    return
  }
  if (values['prepare-only'] && values.output !== undefined) throw new Error('Cannot publish with --prepare-only')
  const manifest = await generateManifest(frontend, values)
  const login = manifest.entries.find(e => e.path === '/' && e.type === 'html')
  console.log(`Login HTML ${login.size} bytes, SHA-256 ${login.sha256}`)
  if (values['prepare-only']) return
  const output = resolve(values.output ?? defaultOutput)
  await mkdir(dirname(output), { recursive: true })
  await atomicWrite(output, JSON.stringify(manifest, null, 2) + '\n')
  console.log(`Build ${manifest.build}, ${manifest.entries.length} entries, expires ${manifest.expires_at}`)
  console.log('Wrote ' + output)
}

if (process.argv[1] && resolve(process.argv[1]) === script) {
  run().catch(error => {
    console.error('Integrity generation failed: ' + error.message)
    process.exitCode = 1
  })
}
