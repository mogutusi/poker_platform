// 0126:表情。坐着的人点 😀 → 选「生气」→ 两边都在他座位上看到;另一边屏蔽后就看不到了。
import { expect, test } from '@playwright/test'
import { joinTable } from './helpers'

test('memes pop up on the sender seat for everyone; hide works', async ({ browser }) => {
  test.setTimeout(90_000)
  const room = `meme-${Date.now().toString(36)}`
  const a = await (await browser.newContext({ viewport: { width: 1500, height: 900 } })).newPage()
  const b = await (await browser.newContext({ viewport: { width: 1500, height: 900 } })).newPage()
  await joinTable(a, 'alice', room, 1)
  await joinTable(b, 'bob', room, 2)

  await a.getByTestId('meme-button').click()
  await expect(a.getByTestId('meme-panel')).toBeVisible()
  // 0128:Yang 的 21 个表情包,名字就是文件名
  await expect(a.locator('[data-meme]')).toHaveCount(21)
  await expect(a.getByTestId('meme-panel')).toContainText('什么几把蛋啊')
  await expect(a.getByTestId('meme-panel')).toContainText('poker face')
  await a.waitForTimeout(800) // 图加载
  await a.screenshot({ path: 'test-results/meme-picker.png' })
  await a.locator('[data-meme="nule"]').click()
  await expect(a.getByTestId('meme-panel')).toBeHidden()

  // 发的人自己看到,对面也看到,都挂在 1 号座位上
  for (const p of [a, b]) {
    await expect(p.locator('[data-seat="1"] [data-seat-meme="nule"]')).toBeVisible({ timeout: 5_000 })
    await expect(p.locator('[data-seat="2"] [data-seat-meme]')).toHaveCount(0)
  }
  await a.screenshot({ path: 'test-results/meme-angry.png' })
  // 3 秒后消失
  await expect(b.locator('[data-seat-meme]')).toHaveCount(0, { timeout: 6_000 })

  // bob 屏蔽表情:alice 再发,bob 看不到,alice 自己还看得到
  await b.getByTestId('meme-button').click()
  await b.getByTestId('meme-hide').check()
  await b.getByTestId('meme-button').click()
  await a.getByTestId('meme-button').click()
  await a.locator('[data-meme="kuangxiao"]').click()
  await expect(a.locator('[data-seat="1"] [data-seat-meme="kuangxiao"]')).toBeVisible({ timeout: 5_000 })
  await b.waitForTimeout(800)
  await expect(b.locator('[data-seat-meme]')).toHaveCount(0)
  // bob 自己发的,自己照样看得到;alice 也看到
  await b.getByTestId('meme-button').click()
  await b.locator('[data-meme="siu"]').click()
  await expect(b.locator('[data-seat="2"] [data-seat-meme="siu"]')).toBeVisible({ timeout: 5_000 })
  await expect(a.locator('[data-seat="2"] [data-seat-meme="siu"]')).toBeVisible({ timeout: 5_000 })

  // 手牌进行中也能发(表情不挡操作)
  await a.getByRole('button', { name: /Start Game/i }).click()
  await expect(a.locator('text=/In game/i')).toBeVisible({ timeout: 10_000 })
  await a.waitForTimeout(1500) // 等发牌动画
  await a.getByTestId('meme-button').click()
  await a.locator('[data-meme="deyi"]').click()
  await expect(a.locator('[data-seat="1"] [data-seat-meme="deyi"]')).toBeVisible({ timeout: 5_000 })
  await b.getByTestId('meme-button').click()
  await b.getByTestId('meme-hide').uncheck()
  await b.getByTestId('meme-button').click()
  await b.getByTestId('meme-button').click()
  await b.locator('[data-meme="poker-face"]').click()
  await a.waitForTimeout(500)
  await a.screenshot({ path: 'test-results/meme-midhand.png' })
})
