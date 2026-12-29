// 大厅枢纽 + 两个新页面的浏览器验证。
// 大厅的规则是「摘要 + 入口」:每个模块在大厅只给摘要,点进去看全量。
//
// 前置:后端在跑(见 docs/dev.md)。

import { expect, test, type Page } from '@playwright/test'

const K_USER = '00112233445566778899aabbccddeeff'
const PASSWORD = 'devpass123'

/** 每个用例用不同 dev 账号:同账号在用例间会互相顶替连接。 */
const DEV_USERS = ['alice', 'bob', 'carol', 'dave', 'eve', 'frank']
function pickUser(title: string): string {
  let h = 0
  for (const ch of title) h = (h * 31 + ch.charCodeAt(0)) >>> 0
  return DEV_USERS[h % DEV_USERS.length]
}

async function login(page: Page, user: string): Promise<void> {
  await page.goto('/')
  await signIn(page, user)
}

async function signIn(page: Page, user: string): Promise<void> {
  await page.getByLabel(/Username/i).fill(user)
  await page.getByLabel(/Password/i).fill(PASSWORD)
  await page.getByLabel(/K_user/i).fill(K_USER)
  await page.locator('button[type="submit"]').click()
  await expect(page).toHaveURL(/\/lobby/, { timeout: 15_000 })
}

test.describe('大厅枢纽', () => {
  test('大厅展示牌桌总榜摘要，余额排行和充值记录可单独进入', async ({ page }, testInfo) => {
    await login(page, pickUser(testInfo.title))
    await expect(page.getByText('按已结算牌局的净盈亏排名。')).toBeVisible()
    await expect(page.getByTestId('leaderboard-entry').first().or(page.getByTestId('leaderboard-empty'))).toBeVisible()
    await page.getByRole('button', { name: '余额排行' }).click()
    await expect(page.getByTestId('balance-total')).toBeVisible({ timeout: 10_000 })
    await page.getByTestId('nav-lobby').click()
    await page.getByRole('button', { name: '充值记录' }).click()
    await expect(page.getByRole('tab', { name: '充值记录' })).toHaveAttribute('aria-selected', 'true')
  })

  test('头像卡片进设置页,四块功能都在', async ({ page }, testInfo) => {
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(String(e)))
    await login(page, pickUser(testInfo.title))

    // 账号设置只有这一个入口,不另加导航项。
    await page.getByTestId('profile-card').click()
    await expect(page).toHaveURL(/\/settings/, { timeout: 10_000 })

    await expect(page.getByText('我的资料')).toBeVisible()
    await expect(page.getByText('更改昵称')).toBeVisible()
    await expect(page.getByText('修改密码')).toBeVisible()
    // K_user 轮换的出口——这是本页存在的关键理由:轮换后没地方换钥匙就会登不进来。
    await expect(page.getByText('更换 K_user 密钥')).toBeVisible()

    // 只回大厅一个出口
    await page.getByTestId('nav-lobby').click()
    await expect(page).toHaveURL(/\/lobby/, { timeout: 10_000 })

    expect(errors, `页面抛出未捕获错误:\n${errors.join('\n')}`).toEqual([])
  })

  test('数据页签能打开,给出可读的空态或统计(手牌历史已搬到这里)', async ({ page }, testInfo) => {
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(String(e)))
    await login(page, pickUser(testInfo.title))

    // 大厅不再放手牌历史;顶部导航的「数据」页签是新入口
    await expect(page.getByTestId('history-entry')).toHaveCount(0)
    await page.getByTestId('nav-stats').click()
    await expect(page).toHaveURL(/\/stats/, { timeout: 10_000 })

    // 有记录就出统计 + 热力图,没有就给空态——两者都不能是白屏。
    await expect(page.locator('text=/还没有打过牌|起手牌热力图|加载中/').first()).toBeVisible({ timeout: 15_000 })

    await expect(page.getByRole('combobox')).toHaveCount(0)
    await expect(page.getByText(/^我的数据 · /)).toBeVisible()
    await page.getByRole('tab', { name: '今日' }).click()
    await expect(page.getByText(/今天还没打牌|起手牌热力图/).first()).toBeVisible()

    // 导航能回大厅(客户端跳转,会话不丢)
    await page.getByTestId('nav-lobby').click()
    await expect(page.getByTestId('profile-card')).toBeVisible({ timeout: 10_000 })
    expect(errors, `页面抛出未捕获错误:\n${errors.join('\n')}`).toEqual([])
  })
})

test('退出再换账号，等待新统计期间也不显示旧玩家的内容', async ({ page }) => {
  await login(page, 'alice')
  await page.getByTestId('nav-stats').click()
  const previous = page.getByText('我的数据 · alice', { exact: true })
  await expect(previous).toBeVisible()
  await page.getByTestId('nav-lobby').click()
  await page.getByRole('button', { name: '退出登录' }).click()
  await expect(page.getByLabel(/Username/i)).toBeVisible()
  // 保持同一文档，不用 page.goto() 帮应用清理旧状态。
  await signIn(page, 'bob')
  const blocked = Promise.withResolvers<void>()
  await page.route('**/stats/me', async route => {
    await blocked.promise
    await route.continue()
  })
  await page.getByTestId('nav-stats').click()
  try {
    await expect(page.getByText('正在加载数据…')).toBeVisible()
    await expect(previous).toHaveCount(0)
    await expect(page.getByTestId('stats-overview')).toHaveCount(0)
    await expect(page.getByTestId('history-list')).toHaveCount(0)
  } finally {
    blocked.resolve()
  }
  await expect(page.getByText('我的数据 · bob', { exact: true })).toBeVisible()
  await expect(previous).toHaveCount(0)
})

test.describe('公开排行与资金', () => {
  test('公开榜可查看总榜、月榜和历史月份，切换指标与排序不访问个人接口', async ({ page }, testInfo) => {
    await login(page, pickUser(testInfo.title))
    const paths: string[] = []
    page.on('request', req => {
      const path = new URL(req.url()).pathname
      if (req.method() === 'POST' && (path.startsWith('/leaderboard') || path.startsWith('/stats/') || path === '/hands')) paths.push(path)
    })
    await page.getByTestId('leaderboard-more').click()
    await expect(page.getByRole('tab', { name: '总榜' })).toHaveAttribute('aria-selected', 'true')
    const first = page.getByTestId('leaderboard-row').first()
    const loaded = first.or(page.getByTestId('leaderboard-empty'))
    await expect(loaded).toBeVisible({ timeout: 10_000 })
    const metric = page.getByLabel('排名指标')
    await expect(metric).toHaveValue('net')
    await expect(metric.locator('option')).toHaveCount(26)
    await expect(metric.locator('option[value="emote_hands"]')).toHaveCount(0)
    if (await first.count()) {
      await expect(first).toContainText('#1')
      await expect(first.getByTestId('rival-summary')).toContainText('赢谁最多')
      await expect(first.getByTestId('rival-summary')).toContainText('输谁最多')
      await first.getByRole('button').click()
      const details = page.getByTestId('public-details')
      await expect(details.locator('dt')).toHaveCount(26)
      await expect(details.locator('dt').filter({ hasText: '赢谁最多' })).toHaveCount(1)
      await expect(details.locator('dt').filter({ hasText: '输谁最多' })).toHaveCount(1)
      await expect(details).not.toContainText(/表情采集手数|已采集/)
      await expect(details.getByTestId('player-emote-usage')).toContainText('常用表情')
      await expect(details).toContainText('发送表情数')
      await expect(details).toContainText('VPIP')
      await expect(details).toContainText('每手表情数')
      await expect(details.locator('dt').filter({ hasText: '平均思考时间' })).toHaveCount(1)
      await expect(details.locator('dt').filter({ hasText: '27 赢牌局数' })).toHaveCount(1)
      await expect(details).not.toContainText(/底牌|起手牌|热力图/)
    }

    for (const key of ['most_won_from', 'most_lost_to']) {
      await metric.selectOption(key)
      await expect(loaded).toBeVisible()
      if (await first.count()) {
        const amount = first.getByRole('button').locator('strong')
        await expect(amount).toHaveText(key === 'most_won_from' ? /^(?:\+[\d,]+|—)$/ : /^(?:-[\d,]+|—)$/)
      }
    }

    await metric.selectOption('avg_think_seconds')
    await expect(loaded).toBeVisible()
    if (await first.count()) {
      await expect(first.getByRole('button')).toContainText(/已计时 [\d,]+ 次操作/)
    }

    await metric.selectOption('seven_deuce_wins')
    await expect(loaded).toBeVisible()
    if (await first.count()) {
      await expect(page.getByText(/拿 2 和 7 赢得底池就算一手/)).toBeVisible()
      await expect(first.getByRole('button').locator('strong')).toHaveText(/^(?:[\d,]+ 手|—)$/)
    }

    const position = page.getByLabel('牌桌位置')
    expect(await position.locator('option').evaluateAll(options => options.map(opt => (opt as HTMLOptionElement).value))).toEqual([
      '', 'BTN', 'BTN/SB', 'SB', 'BB', 'UTG', 'UTG+1', 'UTG+2', 'LJ', 'HJ', 'CO',
    ])
    await position.selectOption('BTN/SB')
    await metric.selectOption('three_bet')
    await expect(page.getByRole('button', { name: '比率', exact: true })).toHaveAttribute('aria-pressed', 'true')
    await page.getByRole('button', { name: '达成次数', exact: true }).click()
    await expect(loaded).toBeVisible()
    await page.getByRole('button', { name: '机会数', exact: true }).click()
    await expect(loaded).toBeVisible()
    await page.getByRole('tab', { name: '月榜' }).click()
    await expect(position).toHaveValue('BTN/SB')
    await expect(page.getByRole('button', { name: '机会数', exact: true })).toHaveAttribute('aria-pressed', 'true')
    await position.selectOption('CO')
    await metric.selectOption('bb_hands')
    await expect(loaded).toBeVisible()
    await position.selectOption('')
    const month = page.getByLabel('统计月份（北京时间）')
    await expect(month).toBeVisible()
    const current = await month.inputValue()
    await expect(month).toHaveAttribute('max', current)
    await expect(page.getByRole('button', { name: '下个月' })).toBeDisabled()
    await page.getByRole('button', { name: '上个月' }).click()
    await expect(month).not.toHaveValue(current)
    await metric.selectOption('emotes_per_hand')
    await page.getByRole('button', { name: '降序' }).click()
    await expect(page.getByRole('button', { name: '升序' })).toBeVisible()
    await expect(loaded).toBeVisible()
    await page.getByRole('button', { name: '本月' }).click()
    await expect(month).toHaveValue(current)
    await expect(loaded).toBeVisible()
    expect(new Set(paths)).toEqual(new Set(['/leaderboard/stats']))
    await expect(page.getByTestId('hand-heatmap')).toHaveCount(0)
    await page.getByTestId('nav-lobby').click()
    await expect(page.getByTestId('leaderboard-more')).toBeVisible()
  })

  test('手机上可查全服余额、按月充值排行与逐笔发放，时段不改变当前余额', async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 360, height: 800 })
    await login(page, pickUser(testInfo.title))
    await page.getByRole('button', { name: '余额排行' }).click()
    const total = page.getByTestId('balance-total')
    await expect(total).toBeVisible({ timeout: 10_000 })
    const totalNow = await total.textContent()
    await expect(page.getByTestId('balance-row').first()).toContainText('#1')
    const metric = page.getByLabel('排名指标')
    await expect(metric.locator('option')).toHaveCount(5)
    await metric.selectOption('credit_count')
    await page.getByRole('button', { name: '按月' }).click()
    await page.getByRole('button', { name: '上个月' }).click()
    const month = page.getByLabel('统计月份（北京时间）')
    const previous = await month.inputValue()
    await expect(total).toHaveText(totalNow!)
    await page.getByRole('tab', { name: '充值记录' }).click()
    await expect(month).toHaveValue(previous)
    await expect(page.getByTestId('credit-list').or(page.getByText('所选时段暂无充值记录。'))).toBeVisible()
    await page.getByRole('button', { name: '全部', exact: true }).click()
    await expect(page.getByTestId('credit-list').or(page.getByText('所选时段暂无充值记录。'))).toBeVisible()
    await page.getByRole('tab', { name: '月榜' }).click()
    await metric.selectOption('fold_to_three_bet')
    await expect(page.getByTestId('leaderboard-list').or(page.getByTestId('leaderboard-empty'))).toBeVisible()
    const widthFits = await page.locator('main').evaluate(el => el.scrollWidth <= el.clientWidth)
    expect(widthFits).toBe(true)
  })

  test('公开榜请求失败可重试，资金入口仍可用', async ({ page }, testInfo) => {
    await login(page, pickUser(testInfo.title))
    await expect(page.getByTestId('leaderboard-entry').first().or(page.getByTestId('leaderboard-empty'))).toBeVisible()
    await page.route('**/leaderboard/stats', route => route.abort())
    await page.getByTestId('nav-leaderboard').click()
    await expect(page.getByRole('button', { name: '重试' })).toBeVisible()
    await page.unroute('**/leaderboard/stats')
    await page.getByRole('button', { name: '重试' }).click()
    await expect(page.getByTestId('leaderboard-list').or(page.getByTestId('leaderboard-empty'))).toBeVisible()
    await page.getByRole('tab', { name: '余额排行' }).click()
    await expect(page.getByTestId('balance-total')).toBeVisible()
  })
})
