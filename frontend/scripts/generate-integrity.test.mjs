import assert from 'node:assert/strict'
import { execFileSync, spawn } from 'node:child_process'
import { createHash } from 'node:crypto'
import { once } from 'node:events'
import { existsSync } from 'node:fs'
import { cp, mkdir, mkdtemp, readFile, rm, stat, symlink, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { generateManifest } from './generate-integrity.mjs'

const source = dirname(dirname(fileURLToPath(import.meta.url)))
const stamp = { 'issued-at': '2026-12-29T12:00:00Z' }
const sha = bytes => createHash('sha256').update(bytes).digest('hex')
const marker = digest => `<meta name="poker-resources-sha256" content="${digest}">`
const pageContent = page => `<!DOCTYPE html>\r\n<html><head><title>牌桌</title></head><body>${page}</body></html>`

function expectedDigest(manifest) {
  const rows = manifest.entries.filter(e => !(e.path === '/' && e.type === 'html'))
    .map(e => [e.type, e.path, e.size, e.sha256].join('\t'))
  return sha(Buffer.from(['poker-resources-v1', manifest.build, ...rows, ''].join('\n'), 'utf8'))
}

async function tempDir(t) {
  const root = await mkdtemp(join(tmpdir(), 'poker-integrity-'))
  t.after(() => rm(root, { recursive: true, force: true }))
  return root
}

async function fixture(t) {
  const dir = join(await tempDir(t), 'frontend')
  const put = async (path, data) => {
    await mkdir(dirname(join(dir, path)), { recursive: true })
    await writeFile(join(dir, path), data)
  }
  const page = { dataRoute: '/index.rsc', initialRevalidateSeconds: false }
  await put('.next/BUILD_ID', 'test-build\n')
  await put('.next/prerender-manifest.json', JSON.stringify({ routes: {
    '/': page, '/lobby': { ...page, dataRoute: '/lobby.rsc' },
    '/favicon.ico': { ...page, dataRoute: null }, '/_not-found': { initialStatus: 404 },
  } }))
  for (const page of ['index', 'lobby']) {
    await put('.next/server/app/' + page + '.html', pageContent(page))
    await put('.next/server/app/' + page + '.rsc', Buffer.from([0xff, 0x00, 0x42]))
  }
  await put('.next/server/app/favicon.ico.body', 'icon')
  await put('.next/static/chunks/app.js', 'script')
  await put('.next/static/styles/test.css', 'style')
  await put('.next/static/media/font.woff2', 'font')
  await put('.next/static/chunks/app.js.map', 'source map')
  await put('public/media/一 张.webp', 'image')
  await put('public/README.txt', 'readme')
  await put('public/README.md', 'instructions')
  await put('public/.ignored', 'example')
  return { dir, put }
}

test('hashes raw bytes and uses decoded URL paths, including paired RSC responses', async t => {
  const { dir } = await fixture(t)
  const output = await generateManifest(dir, stamp)
  assert.deepEqual(output, await generateManifest(dir, stamp))
  assert.equal(output.version, 1)
  assert.equal(output.build, 'test-build')
  assert.equal(output.expires_at, '2027-01-05T12:00:00.000Z')
  assert.deepEqual(output.entries.map(e => [e.path, e.type]), [
    ['/', 'html'], ['/', 'rsc'], ['/_next/static/chunks/app.js', 'asset'],
    ['/_next/static/media/font.woff2', 'asset'], ['/_next/static/styles/test.css', 'asset'],
    ['/favicon.ico', 'asset'], ['/lobby', 'html'], ['/lobby', 'rsc'], ['/media/一 张.webp', 'asset'],
  ])
  const index = await readFile(join(dir, '.next/server/app/index.html'))
  assert.equal(index.toString(), pageContent('index').replace('<head>', '<head>' + marker(expectedDigest(output))))
  assert.equal(await readFile(join(dir, '.next/server/app/lobby.html'), 'utf8'), pageContent('lobby'))
  assert.deepEqual(output.entries[0], { type: 'html', path: '/', size: index.length, sha256: sha(index) })
  assert.equal(output.entries[1].sha256, sha(Buffer.from([0xff, 0x00, 0x42])))
})

test('extending validity is idempotent, but edits to JavaScript, root RSC or BUILD_ID change the login hash', async t => {
  const { dir, put } = await fixture(t)
  const index = join(dir, '.next/server/app/index.html')
  let before = await generateManifest(dir, stamp)
  const original = await stat(index, { bigint: true })
  const renewed = await generateManifest(dir, { ...stamp, 'valid-days': '15' })
  const current = await stat(index, { bigint: true })
  assert.notEqual(renewed.expires_at, before.expires_at)
  assert.deepEqual(renewed.entries, before.entries)
  assert.equal(current.ino, original.ino)
  assert.equal(current.mtimeNs, original.mtimeNs)
  for (const path of ['.next/static/chunks/app.js', '.next/server/app/index.rsc', '.next/BUILD_ID']) {
    await put(path, 'changed')
    const after = await generateManifest(dir, stamp)
    assert.notEqual(before.entries[0].sha256, after.entries[0].sha256)
    assert.equal(await readFile(index, 'utf8'), pageContent('index').replace('<head>', '<head>' + marker(expectedDigest(after))))
    before = after
  }
})

test('rejects duplicate, misplaced or malformed markers without modifying the login page', async t => {
  const { dir, put } = await fixture(t)
  const valid = marker('a'.repeat(64))
  for (const head of ['<head>' + valid + valid, '<head> ' + valid, '<head>' + marker('abc'),
    '<head>' + valid.toUpperCase(), '<header>']) {
    const page = pageContent('index').replace('<head>', head)
    await put('.next/server/app/index.html', page)
    await assert.rejects(generateManifest(dir, stamp), /marker|<head>/)
    assert.equal(await readFile(join(dir, '.next/server/app/index.html'), 'utf8'), page)
  }
})

test('a warm route-cache remains consistent and unrelated content drift is rejected', async t => {
  const { dir, put } = await fixture(t)
  const key = '/route-cache/APP_PAGE/' + 'f'.repeat(64) + '/$/index'
  const cache = '.next/server' + key + '.html'
  const index = join(dir, '.next/server/app/index.html')
  await put('.next/server/app/index.meta', JSON.stringify({ routeCache: { key } }))
  await generateManifest(dir, stamp)
  assert.equal(existsSync(join(dir, cache)), false)
  await put(cache, pageContent('index'))
  await generateManifest(dir, stamp)
  assert.deepEqual(await readFile(join(dir, cache)), await readFile(index))
  const original = await readFile(index)
  await put(cache, pageContent('different'))
  await put('.next/static/chunks/app.js', 'new JS')
  await assert.rejects(generateManifest(dir, stamp), /route-cache differs/)
  assert.deepEqual(await readFile(index), original)
})

test('postbuild only prepares the login HTML, while publishing also patches unmarked builds', async t => {
  const { dir, put } = await fixture(t)
  const { scripts } = JSON.parse(await readFile(join(source, 'package.json'), 'utf8'))
  assert.equal(scripts.postbuild, 'node scripts/generate-integrity.mjs --prepare-only')
  const launch = join(dir, 'scripts/generate-integrity.mjs')
  await mkdir(dirname(launch))
  await cp(join(source, 'scripts/generate-integrity.mjs'), launch)
  const publication = join(dirname(dir), 'integrity/login.json')
  await mkdir(dirname(publication))
  await writeFile(publication, 'previous release')
  execFileSync(process.execPath, [launch, '--prepare-only'], { cwd: dir })
  const login = join(dir, '.next/server/app/index.html')
  const prepared = await readFile(login)
  assert.equal(await readFile(publication, 'utf8'), 'previous release')
  assert.match(prepared.toString(), /<head><meta name="poker-resources-sha256" content="[0-9a-f]{64}">/)
  await put('.next/server/app/index.html', pageContent('index'))
  execFileSync(process.execPath, [launch, '--issued-at', stamp['issued-at']], { cwd: dir })
  const released = JSON.parse(await readFile(publication, 'utf8'))
  assert.equal(released.entries[0].sha256, sha(prepared))
  assert.deepEqual(await readFile(login), prepared)
})

test('supports configurable UTC validity and rejects ambiguous dates or invalid lifetimes', async t => {
  const { dir } = await fixture(t)
  const short = await generateManifest(dir, { ...stamp, 'valid-days': '1' })
  assert.equal(short.expires_at, '2026-12-30T12:00:00.000Z')
  const exact = await generateManifest(dir, { ...stamp, 'expires-at': '2026-12-29T15:00:00Z' })
  assert.equal(exact.expires_at, '2026-12-29T15:00:00.000Z')
  for (const options of [
    { 'valid-days': '0' }, { 'valid-days': '1.1' }, { 'expires-at': stamp['issued-at'] },
    { 'issued-at': '2026-02-30T00:00:00Z' }, { 'issued-at': '2026-12-29T12:00:00' },
    { 'expires-at': exact.expires_at, 'valid-days': '1' },
  ]) await assert.rejects(generateManifest(dir, { ...stamp, ...options }))
})

test('refuses missing payloads, duplicate asset paths and aliases', async t => {
  const { dir, put } = await fixture(t)
  await put('public/_next/static/chunks/app.js', 'override')
  await assert.rejects(generateManifest(dir), /Duplicate/)
  await rm(join(dir, 'public/_next/static/chunks/app.js'))
  await symlink(join(dir, 'public/README.md'), join(dir, 'public/alias.js'))
  await assert.rejects(generateManifest(dir), /Symlink/)
  await rm(join(dir, '.next/server/app/index.rsc'))
  await assert.rejects(generateManifest(dir), /index\.rsc/)
})

// Run after next build. Use a disposable copy so Next never mutates the release output.
// The requested port is dedicated to this local verification.
test('production next start serves the manifest bytes for every page, RSC, prefetch and asset', {
  skip: !existsSync(join(source, '.next/BUILD_ID')), timeout: 120000,
}, async t => {
  const dir = await tempDir(t)
  for (const path of ['.next', 'next.config.js', 'package.json', 'public']) {
    await cp(join(source, path), join(dir, path), {
      recursive: true, filter: item => item !== join(source, '.next/cache'),
    })
  }
  await symlink(join(source, 'node_modules'), join(dir, 'node_modules'), 'junction')
  const manifest = await generateManifest(dir, stamp)
  const digest = expectedDigest(manifest)
  const html = await readFile(join(dir, '.next/server/app/index.html'), 'utf8')
  assert.equal(html.split('poker-resources-sha256').length, 2)
  assert.ok(html.includes('<head>' + marker(digest)))
  t.diagnostic(`resources ${digest}, login ${manifest.entries[0].sha256}, ${manifest.entries[0].size} bytes`)
  const server = spawn(process.execPath, ['node_modules/next/dist/bin/next', 'start', '-H', '127.0.0.1', '-p', '19041'], {
    cwd: dir, env: { ...process.env, NODE_ENV: 'production', NEXT_TELEMETRY_DISABLED: '1' },
    stdio: ['ignore', 'pipe', 'inherit'],
  })
  try {
    await new Promise((resolve, reject) => {
      server.once('error', reject)
      server.once('exit', code => reject(new Error('next start failed with ' + code)))
      server.stdout.on('data', chunk => { if (chunk.toString().includes('Ready in')) resolve() })
    })
    let checked = 0
    for (const entry of manifest.entries) {
      const { type, path } = entry
      for (const prefetch of type === 'rsc' ? [false, true] : [false]) {
        const headers = {}
        if (type === 'rsc') headers.RSC = '1'
        if (prefetch) headers['Next-Router-Prefetch'] = '1'
        const query = type === 'rsc' ? '?room=test&_rsc=probe' : type === 'html' ? '?room=test' : ''
        const response = await fetch('http://127.0.0.1:19041' + encodeURI(path) + query, {
          headers, redirect: 'error', signal: AbortSignal.timeout(10000),
        })
        const which = type + ' ' + path
        assert.equal(response.status, 200, which)
        const mime = response.headers.get('content-type')
        if (type === 'rsc') assert.match(mime, /^text\/x-component/, which)
        if (type === 'html') assert.match(mime, /^text\/html/, which)
        if (path.endsWith('.js')) assert.match(mime, /javascript/, which)
        const bytes = Buffer.from(await response.arrayBuffer())
        assert.equal(bytes.length, entry.size, which)
        assert.equal(sha(bytes), entry.sha256, which)
        checked++
      }
    }
    t.diagnostic(`${checked} responses matched ${manifest.entries.length} release entries`)
  } finally {
    if (server.exitCode === null && server.signalCode === null) {
      const stopped = once(server, 'exit')
      server.kill('SIGTERM')
      await stopped
    }
  }
})
