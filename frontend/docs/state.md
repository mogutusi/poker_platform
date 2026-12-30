# 状态与场景映射

一句话:`StateSnapshot` 是整份真相,事件是它的增量;界面上的每个操作都对应一条 `ClientMessage`。

## 状态从哪来

进房或重连时,服务器私发一份 `StateSnapshot`,里面是**为你这个收件人投影过的**整桌状态:座位、筹码、当前手牌进度、公共牌,以及**你自己的底牌**(别人的底牌不在里面,是结构性缺位,不是置空)。

之后靠事件增量维护:

| 事件 | 改什么 |
|---|---|
| `HandStarted` | 新一手开始:清上一手的展示、设置盲注位与行动者;底池取 `pot`(**盲注已下,不是 0**)|
| `HoleCards` | 私发,只给自己:填自己的两张底牌 |
| `HandStatusChanged` | 街道推进,带新发的公共牌,以及**本街的 `last_bet` 与 `players[]`**——照抄,别自己推「换街了所以清零」(开局那条 `pre_flop` 上盲注已经在桌上,推错会让整轮 preflop 跟注发成 0,见 [changes/0087](../../service/docs/refactor/changes/0087-reconnect-and-displacement-in-browser.md))|
| `PlayerActed` | 某人行动:更新其筹码/状态、底池、下一个行动者。座位卡片显示的筹码按「在手取 `players[].points`,不在手取 `seats[].points`」合并——服务器快照就是这个口径(`reduce.py` `_state_snapshot`),0106 之前前端只读 seats,座位数字整手牌不动 |
| `HandShowDown` | 按 `reveals` 显示完整亮出的底牌，`first_to_show` 指定先亮者。主动亮出的单张由 `CardsShown` 单独处理。 |
| `HandEnded` | 结算:各家筹码回座——**结算后的座位筹码就在 `stacks` 里,照抄进 seats(按昵称匹配),别拿 winnings/refunds 去加**(0106 / BUG-20)。**注意它不是「清屏」信号**:清上一手的展示挂在 `HandStarted`(见上),`HandEnded` 到达后摊牌结果要留在桌上,见下 |
| `UserJoined` / `UserLeft` / `UserStatusChanged` | 房间成员与状态 |
| `PlayerBoughtIn` | 某人买入 |
| `RoomConfigChanged` | 盲注/买入额被改 |
| `EmoteShown` | 记录该座位最近收到的表情 ID 和展示序号 |
| `FreeEntryVoteUpdated` / `FreeEntryVoteClosed` | 免盲投票面板。`Closed` 带 `passed`/`waived`,**要显示出来**——只拿它关面板的话,用户看到的是面板凭空消失,不知道自己那一票有没有起作用(0089)|

重连的 `StateSnapshot` 会重置待确认操作，恢复当前 `turn_id` 和服务器剩余时间。行动和发两次投票共用 `remaining_ms`，下一手使用 `next_hand.remaining_ms`，输光后的决定时间使用 `bust_remaining_ms`。收到快照时立即显示已经发出的公共牌。

### 结算展示期(摊牌要留在桌上)

`HandShowDown` 与 `HandEnded` 是服务端**同一批**产出的事件(`_settle_and_end` 一次返回),两条报文前后脚到达。所以「手牌一结束就把牌面收掉」等于摊牌根本没被看见——0105 实测是**6 毫秒**。

约定因此是:**`HandEnded` 之后,公共牌与已亮出的底牌继续留在桌上,直到下一手开始。**

- 普通摊牌标出首亮者。多人亮牌时先亮该玩家的两张牌，约 400 毫秒后显示其余公开牌和结算。已主动公开的单张和本人的底牌保持可见。全下、发两次和没有首亮字段的旧版服务维持同时亮牌。
- `HandStarted`、`StateSnapshot` 和离房重置（`resetRoom`）会同时清空 `reveals` 与 `firstToShow`，取消未完成的分步显示。
- **`HandStarted` 那次清空从此是隐私红线,不只是整洁**:漏清的话,上一手对手的底牌会在**整局新牌**里一直朝上。在摊牌还渲染不出来的年代漏清是看不见的,现在看得见了,所以 `room.test.ts` 有两条用例分别钉住 `HandStarted` 与 `StateSnapshot` 这两次清空。
- **底池不留**:钱已经付出去了,继续显示会让人以为桌上还有筹码;赢了多少由结算面板说。
- 无人跟注时 `reveals` 为空。主动亮牌或领取 7-2 奖励公开的牌仍会保留在 `shownCards`。
- **展示期中途重连会丢**:`StateSnapshot` 清 `reveals`,因为服务器不保存已结束手牌的摊牌。前端**不许**为此自己留一份——那就是凭空造真相。

这条不违反不变量 1:留在屏幕上的每一张牌都是服务器发过来的,前端只是没有提前把它擦掉。展示窗口本身属于「[UI 局部状态](#ui-局部状态归谁)」那一类。

## 事件顺序是有契约的

后端保证单连接严格保序(见 [service/docs/architecture.md](../../service/docs/architecture.md)),所以可以放心按到达顺序处理,不需要自己排序或缓冲。

## 场景 → 命令映射

合并进来的三个页面已经把界面设计好了([changes/0076](../../service/docs/refactor/changes/0076-frontend-merge.md)),接线就是把每个交互接到对应命令上。

### 登录页 `/`

| 界面 | 实际做什么 |
|---|---|
| 账号 + 密码 + `K_user` | `POST /user/login`(见 [transport.md](transport.md)) |
| 登录成功 | 存 `session_token` 到内存,连 ws,跳 `/lobby` |

登录页按账号查找本机记录，使用登录密码解锁 `K_user`。没有记录时需手动输入密钥或选择本机原有密钥。登录成功后加密保存。若在别处改过密码，可用旧密码解锁一次或重新输入密钥。切换账号会清空手动输入的密码和密钥。登录页与设置页均可忘记本机密钥，详见[传输层说明](transport.md)。

### 大厅 `/lobby`

| 界面 | 实际做什么 |
|---|---|
| 房间列表 | `POST /lobby/rooms`(信封,0094)→ `{rooms: RoomMeta[]}`(id、盲注、买入、座位数、在座/观战人数、状态) |
| 牌桌总榜摘要 | `POST /leaderboard/stats` 取净盈亏最高的五名玩家，另有余额及充值记录入口 |
| 进入房间 | ws 发 `join_room{room}`;房不存在就动态建房 |

**这里有个设计取舍要说清楚。** 原 UI 的大厅直接画了一张 9 座的桌子,点空座就进牌桌。但后端是多房间模型,而 `/lobby/rooms` 只给房间的**汇总信息**(人数、盲注),给不出每个座位上是谁——逐座位的详情要 `join_room` 之后由 `StateSnapshot` 带来。

所以调整为:**大厅展示房间列表(沿用现有的卡片与排行榜视觉),选座挪到牌桌页**。进房后你是观战状态,在牌桌上点空座才是 `sit_down`。这既符合后端的命令序,也符合真实牌桌的体验(先入座、再买入、再准备)。原大厅那套座位视觉不浪费,直接复用到牌桌页。

### 数据 `/stats` 和排行榜 `/leaderboard`

- 登录后从 `POST /leaderboard/stats` 查看总榜和北京时间自然月榜。默认按已结算的净盈亏降序排列。切换指标或升降序时，服务端重新排名，成绩相同的玩家并列，缺少样本时名次显示为「—」。可按牌桌位置筛选。九项比例支持按比率、达成次数或机会数分别排名，零次机会只参与机会数排名。详情只用公开的行动、结算和表情计数。表情频率以开始采集后的手数为分母。
- `POST /leaderboard` 支持按总余额、账户余额、桌上筹码、充值金额和次数排序。全服总额由服务端提供。账户与桌上余额始终反映当前状态。查询月份只影响充值金额、次数和 `POST /leaderboard/credits` 返回的公开记录。开服积分在记录中单独标注，不计入充值。公开视图不请求管理员的审批、备注或审计账本。
- 个人统计只对本人开放。服务端按登录会话确定身份，`POST /stats/me` 只接受时间范围 `since` 和回填进度选项 `report_progress`。页面不提供切换玩家的入口。起手牌热力图、个人盈亏曲线、位置明细和逐手历史保留在个人页。
- 展开手牌时通过 `POST /hands` 按记录编号读取单手详情，展示服务端允许公开的内容。公开榜不会请求或推算其他玩家的手牌。
- `SessionView` 按会话挂载这两个页面。退出时卸载历史和统计，重新登录时从空状态请求数据。已发出的请求和进度轮询在会话切换后不能把旧结果交给新账号。

### 牌桌 `/game`

进房后的完整命令序:

```
join_room{room}          → 你在房间里,状态 WATCHING,收到 StateSnapshot
sit_down{seat, wait_for_big_blind}  → 观战 → 就座
buy_in{seat, amount, expected_points} → 用户看到的座位余额仍相符时买入
set_user_status{ready}   → 准备好了
start_hand               → 开新一手(任何在房成员都能发)
player_action{turn_id, action, bet_amount?} → fold / check / bet
leave_room               → 退分离桌回大厅
```

| 界面 | 命令 |
|---|---|
| 点空座位 | `sit_down`;界面要让用户选「付盲即玩」还是「等大盲免费」(见 [rules.md](../../service/docs/rules.md) ①) |
| 买入 | `buy_in` |
| 准备 / 取消准备 | `set_user_status` |
| 开始游戏 | `start_hand` |
| 弃牌 / 过牌 / 跟注 / 加注 / all-in | 都是 `player_action`;**跟注、加注、all-in 在协议上都是 `bet`**,区别只在 `bet_amount`(它是本街目标总额,不是增量) |
| 离开 | `leave_room` |
| 房间表情 | `send_emote`，只发 ID |

要拆掉的 mock:`createDeck` 本地发牌、本地推进 preflop→flop→…、本地算底池,全部删掉,改由事件驱动。

### 行动按钮怎么算

`bet_amount` 是**本街目标总额**,不是这次要加多少。所以:

- 跟注 = `bet_amount = last_bet`
- 加注到 X = `bet_amount = X`,下限**用服务器给的 `min_raise_to`**,不要自己套 `last_bet + max(last_raise_size, BB)`
  ——`last_raise_size` 根本不上 wire,自编式子必然在别人大额加注之后算错(BUG-19 就是这么来的,见
  [changes/0088](../../service/docs/refactor/changes/0088-betting-floor-and-vote-on-the-wire.md))
- all-in = `bet_amount = 自己的 points + 本街已下注`;**all-in 不受 `min_raise_to` 限制**

前端可以按这个规则**灰掉**不合法的按钮以改善体验,但**不能据此认定合法**——最终判定在服务器,被拒了就按返回的 `ErrorCode` 提示。

## 错误怎么显示

服务器只回机器可读的 `ErrorCode`(见 `wire.gen.ts` 里的枚举),**文案由前端映射**。这是有意的设计:后端不做多语言。

常见的几个:`NOT_YOUR_TURN` 不是你的回合、`ILLEGAL_ACTION` 这个动作不合法、`INSUFFICIENT_POINTS` 积分不够、`NOT_ENOUGH_PLAYERS` 人不够开局、`RATE_LIMITED` 发太快了。

## UI 局部状态归谁

不是所有状态都来自服务器。分界线:

- **服务器的**:座位、筹码、牌、谁该行动、房间配置、表情广播。
- **前端自己的**:加注滑块当前值、面板开合、动画进度、输入框内容、乐观的「按钮已点击、等回执」置灰,以及**服务器给的东西在屏幕上留多久**(如[结算展示期](#结算展示期摊牌要留在桌上)——留的是服务器发过的原样,只是不提前擦掉)。

前端自己的那部分不要往服务器同步,服务器的那部分不要在本地擅自改。
