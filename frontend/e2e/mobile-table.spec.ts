import { expect, test, type Page } from '@playwright/test'
import { joinTable } from './helpers'

const screens = [[393, 665], [320, 568], [375, 720], [430, 820], [844, 390], [1280, 780]] as const

async function inspectTable(page: Page, name: string, count: number) {
  await expect(page.locator('[data-seat]')).toHaveCount(count)
  for (const [width, height] of screens) {
    await page.setViewportSize({ width, height })
    await expect(page.locator('[data-table-layout]')).toHaveAttribute('data-table-layout',
      width < 540 ? 'portrait' : height < 680 ? 'compact' : 'wide')
    await page.waitForTimeout(350)
    const errors = await page.evaluate(() => {
      const problems: string[] = []
      const rects = (selector: string) => Array.from(document.querySelectorAll(selector), node => node.getBoundingClientRect())
      const groups = [
        rects('[data-seat] .player-plate, [data-empty-seat]'),
        rects('.table-header button, .table-facts, .table-name'),
        rects('[data-testid="table-controls"] button, [data-testid="table-controls"] input:not([type="range"])'),
      ]
      for (const [group, boxes] of groups.entries()) {
        for (const [index, a] of boxes.entries()) {
          if (a.width < 2 || a.height < 2) continue
          if (a.left < -1 || a.right > innerWidth + 1) problems.push(`clipped ${group}/${index}`)
          for (const b of boxes.slice(index + 1)) {
            if (Math.min(a.right, b.right) > Math.max(a.left, b.left) + 2 &&
                Math.min(a.bottom, b.bottom) > Math.max(a.top, b.top) + 2) {
              problems.push(`overlap ${group}/${index}`)
            }
          }
        }
      }
      if (document.documentElement.scrollWidth > innerWidth) problems.push('horizontal scroll')
      return problems
    })
    if (width === 393 || width === 844 || width === 320)
      await page.screenshot({ path: test.info().outputPath(`${name}-${width}.png`), fullPage: true })
    expect.soft(errors, `${name} ${width}x${height}`).toEqual([])
  }
}

test('手机牌桌两种方向下五人和九人均可操作，座位互不遮挡', async ({ browser }) => {
  test.setTimeout(180_000)
  const room = `mobile-${Date.now().toString(36)}`
  const users = ['bob', 'carol', 'dave', 'eve', 'frank', 'alice', 'gina', 'smoke1', 'smoke2']
  const pages: Page[] = []
  try {
    for (const [i, name] of users.entries()) {
      const page = await browser.newPage({ viewport: { width: 393, height: 665 }, hasTouch: true })
      pages.push(page)
      await joinTable(page, name, room, i + 1)
      if (pages.length === 5) {
        await expect(pages[0].getByAltText('Chips').first()).toHaveJSProperty('complete', true)
        await expect.poll(() => pages[0].getByAltText('Chips').first().evaluate(e => (e as HTMLImageElement).naturalWidth)).toBeGreaterThan(0)
        await inspectTable(pages[0], 'five', 5)
      }
    }
    await inspectTable(pages[0], 'nine', 9)
    await pages[0].getByRole('button', { name: 'Start Game' }).click()
    await expect(pages[0].getByTestId('pot-amount')).toBeVisible()
    await inspectTable(pages[0], 'playing', 9)
    // 结束这手并主动离桌，避免让后续用例里的同名测试玩家滞留在牌局中。
    const folds = pages.map(p => p.getByRole('button', { name: 'Fold', exact: true, disabled: false }))
    for (let folded = 0; folded < users.length - 1; folded++) {
      // 九个页面并行查找唯一能弃牌的玩家，等桌面收到弃牌广播再找下一位。
      let actor = -1
      await expect.poll(async () => {
        const enabled = await Promise.all(folds.map(button => button.isVisible()))
        actor = enabled.indexOf(true)
        return enabled.filter(Boolean).length
      }).toBe(1)
      await folds[actor].click()
      if (folded < users.length - 2) {
        await expect(pages[0].locator('[data-fold-tag]')).toHaveCount(folded + 1)
      }
    }
    await expect(pages[0].getByTestId('pot-amount')).toHaveCount(0)
    await Promise.all(pages.map(p => p.getByRole('button', { name: /离开牌桌/ }).click()))
  } finally {
    await Promise.all(pages.map(p => p.close()))
  }
})
