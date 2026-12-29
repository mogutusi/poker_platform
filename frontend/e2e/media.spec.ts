// 仅运行在独立演示库中。用浏览器生成的小色块覆盖头像和表情的完整上传路径。
import { expect, test, type Page } from '@playwright/test'
import { login, openTable } from './helpers'
import { readFileSync } from 'node:fs'

async function upload(page: Page, kind: 'avatar' | 'emote', color: string) {
  const png = await page.evaluate(fill => {
    const canvas = document.createElement('canvas')
    canvas.width = 480
    canvas.height = 360
    const ctx = canvas.getContext('2d')!
    ctx.fillStyle = fill
    ctx.fillRect(0, 0, 480, 360)
    ctx.fillStyle = 'white'
    ctx.fillRect(200, 140, 80, 80)
    return canvas.toDataURL('image/png').split(',')[1]
  }, color)
  await page.getByTestId(kind + '-input').setInputFiles({
    name: 'test.png', mimeType: 'image/png', buffer: Buffer.from(png, 'base64'),
  })
  await page.getByTestId(kind + '-save').click()
  await expect(page.getByTestId(kind + '-save')).toHaveCount(0, { timeout: 10_000 })
}

async function enter(page: Page, room: string, seat: number) {
  await openTable(page, room)
  await page.locator(`[data-empty-seat="${seat}"]`).click()
  await expect(page.getByTestId('meme-button')).toBeVisible({ timeout: 10_000 })
}

test('GIF 和大型动态 WebP 经服务端清洗后仍为动画，头像拒绝动画', async ({ page }) => {
  test.setTimeout(100_000)
  await login(page, 'gina')
  await page.getByTestId('nav-settings').click()
  const webp = { name: 'animation.webp', mimeType: 'image/webp', buffer: readFileSync('public/memes/e-wu.webp') }
  const gif = {
    name: 'animation.gif', mimeType: 'image/gif',
    // 1×1 黑白两帧
    buffer: Buffer.from('47494638396101000100800000000000ffffff21f904000a0000002c000000000100010000020244010021f904000a0000002c00000000010001000002024c01003b', 'hex'),
  }
  await page.getByTestId('avatar-input').setInputFiles(webp)
  await expect(page.getByText('请选择静态 JPG、PNG 或 WebP 图片。')).toBeVisible()
  await expect(page.getByTestId('avatar-save')).toHaveCount(0)
  for (const file of [gif, webp]) {
    await page.getByTestId('emote-input').setInputFiles(file)
    await page.getByTestId('emote-save').click()
    const own = page.locator('[data-media-id]:has([data-delete-emote])').first()
    await expect(own).toBeVisible({ timeout: 15_000 })
    await expect.poll(() => own.locator('img').evaluate(img => {
      const src = (img as HTMLImageElement).src
      return src.startsWith('data:image/webp;base64,') && atob(src.split(',')[1]).includes('ANMF')
    }), { timeout: 12_000 }).toBe(true)
    await own.locator('[data-delete-emote]').click()
    await page.getByRole('button', { name: '确认删除表情' }).click()
    await expect(own).toHaveCount(0)
  }
})

test('上传和更换头像，收藏内置和共享表情，跨账号发送，删除自己的作品', async ({ browser }) => {
  test.setTimeout(100_000)
  const a = await browser.newPage()
  const b = await browser.newPage()
  const room = 'media-' + Date.now()
  try {
    await login(a, 'gina')
    await a.getByTestId('nav-settings').click()
    await a.getByTestId('avatar-input').setInputFiles({
      name: 'not-an-image.png', mimeType: 'image/png', buffer: Buffer.from('invalid'),
    })
    await expect(a.getByText('请选择静态 JPG、PNG 或 WebP 图片。')).toBeVisible()
    await expect(a.getByTestId('avatar-save')).toHaveCount(0)
    await upload(a, 'avatar', '#cc6600')
    const picture = a.locator('[data-custom-avatar]')
    await expect(picture).toHaveAttribute('src', /^data:image\/webp;base64,/)
    const previous = await picture.getAttribute('src')
    await upload(a, 'avatar', '#226699')
    await expect.poll(() => picture.getAttribute('src')).not.toBe(previous)
    await expect(picture).toHaveJSProperty('complete', true)
    const library = a.getByRole('region', { name: '公共表情库' })
    const builtin = library.locator('[data-media-id="nule"]')
    await builtin.getByRole('button', { name: '收藏 怒了' }).click()
    await builtin.getByRole('button', { name: '取消收藏 怒了' }).click()
    await expect(builtin.getByRole('button', { name: '收藏 怒了' })).toBeVisible()
    await upload(a, 'emote', '#239961')
    const own = library.locator('[data-delete-emote]').first()
    await expect(own).toBeVisible()
    const id = await own.getAttribute('data-delete-emote')
    expect(id).toMatch(/^m_[a-f0-9]{24}$/)
    await login(b, 'frank')
    await b.getByTestId('nav-settings').click()
    const item = b.locator(`[data-media-id="${id}"]`)
    await expect(item.locator('[data-delete-emote]')).toHaveCount(0)
    await item.getByRole('button', { name: /^收藏 / }).click()
    await expect(item.getByRole('button', { name: /^取消收藏 / })).toBeVisible()
    await enter(a, room, 1)
    await enter(b, room, 2)
    await expect(b.locator('[data-seat="1"] [data-custom-avatar]')).toBeVisible()
    await b.getByTestId('meme-button').click()
    const panel = b.getByTestId('meme-panel')
    await panel.getByRole('button', { name: '收藏', exact: true }).click()
    await panel.locator(`[data-meme="${id}"]`).click()
    await Promise.all([a, b].map(p => expect(p.locator(`[data-seat="2"] [data-seat-meme="${id}"] img`))
      .toHaveAttribute('src', /^data:image\/webp;base64,/)))
    for (const p of [a, b]) {
      await p.getByRole('button', { name: '离开牌桌', exact: true }).click()
      await p.getByTestId('nav-settings').click()
    }
    await a.locator(`[data-delete-emote="${id}"]`).click()
    await a.getByRole('button', { name: '确认删除表情' }).click()
    await expect(a.getByText('作品已删除。')).toBeVisible()
    await b.getByRole('button', { name: '刷新表情库' }).click()
    await expect(item).toHaveCount(0)
    await a.getByTestId('avatar-delete').click()
    await a.getByRole('button', { name: '确认删除头像' }).click()
    await expect(a.getByText('已恢复默认头像。')).toBeVisible()
    await expect(picture).toHaveCount(0)
  } finally {
    await Promise.all([a.close(), b.close()])
  }
})
