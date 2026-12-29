# 后端对接手册(写给前端)

> 这份文档帮你**理解服务器是怎么工作的**,以及**每个接口该怎么用**。它不规定你的前端代码怎么组织——状态管理、组件划分都是你的事;但协议形状、加密算法、语义约定是双方的契约,照这里写。
>
> 更细的资料:ws 消息逐条目录见 [wire-protocol-guide.md](../service/docs/wire-protocol-guide.md);类型永远以生成的 [`src/types/wire.gen.ts`](src/types/wire.gen.ts) 为准。

---

## 1. 服务器的心智模型:一问一答的状态机

后端是**单进程、内存权威**的状态机。理解下面五句话,大部分接口行为都能推出来:

1. **你发出去的每条消息都是一个「命令」**,进入服务器唯一的串行队列,一条一条处理。没有并发竞态——你不用担心"两个请求打架"。
2. **牌局的一切结果由服务器算**。前端只负责:把用户意图发出去、把服务器推来的消息渲染出来。**不要在前端实现任何牌局规则**(谁赢、能不能加注、边池怎么分)——本地算的和服务器算的对不上时,以服务器为准,而且服务器不会告诉你它和你想的不一样。
3. **成功 = 广播,失败 = 私发 error**。命令合法,所有相关人(包括你)会收到广播消息;命令非法,只有你会收到一条 `error`,世界没有任何变化。所以前端不需要"乐观更新再回滚"——等消息驱动渲染即可,内网延迟毫秒级。
4. **断线不丢状态(在座者),重连拿快照**。**坐在桌上**的玩家掉线后座位和筹码保留一段时间(默认 90 秒,从断线时刻起算),窗口内重连成功服务器会私发一条 `state_snapshot`,一次性给你整桌当前状态。**前端不需要事件回放/补历史**——任何时候拿到 `state_snapshot` 就把桌面整个重建一遍。两个例外要知道:**观战者掉线会被立即移出房间**(没有座位筹码,重进零成本)——重连后在大厅,想回去就再发一次 `join_room`;**在大厅重连不会收到任何消息**(没有状态可对齐),别把"等到快照"当成重连完成的信号。
5. **心跳不用你操心**。协议里没有任何应用层 ping 消息,也**不需要**你实现:死连接由 WebSocket 协议层的自动 ping/pong 检测(服务器每 20 秒发协议 ping,浏览器的 `WebSocket` 自动回 pong,对 JS 完全透明)。静默观战几小时也不会被误判掉线。

另外两条有用的保证:

- **单连接严格保序**:同一条 ws 上,消息到达顺序 = 服务器发送顺序,放心按序处理。
- **同一账号只有一条有效连接**:同一昵称开第二条连接,旧连接被静默顶掉(新连接收快照对齐)。这是特性(换设备/刷新页面),不是 bug。

## 2. 用户在服务器上的「位置」

```
登录(REST) ──▶ 连上 ws(绑定昵称)──▶ 大厅 ──join_room──▶ 房间 ──leave_room──▶ 回大厅
```

- **大厅**可使用 REST 查看房间列表、排行、钱包和个人资料。登录时如果 WS 恢复了原房间的快照，大厅会显示保留的座位。本手仍有底牌时会提示立即返回，暂离的玩家需要在回桌后主动点击“回来”。
- **房间**:发 `join_room{room}` 进入(先观战)。**房间不存在会自动创建**——房名就是 ID,谁都能建,建的人没有特权,最后一个人离开房间就消失。
- 一个人同时只能在一个房间;想换房先 `leave_room`。
- 观战 → `sit_down` 入座 → `buy_in` 买入筹码 → `set_user_status{"ready_to_play"}` → 有人 `start_hand` 就开打。

## 3. 两条通道:ws 管实时,REST 管查询和账号

| 通道 | 干什么 | 数据新鲜度 |
|---|---|---|
| **WebSocket** | 牌局全部交互、表情包、私信、状态快照 | 实时,内存权威 |
| **REST** | 登录、房间列表、排行榜、手牌历史、个人资料/改密/改昵称 | 落库值,可能滞后几百毫秒 |

一个要点:REST 里看到的积分是**结算落库后的值**,略滞后;桌上的精确筹码以 ws 消息(`state_snapshot`、买入/结算广播)为准。大厅展示用 REST 值完全够。

## 4. 国密加密层(必读,绕不开的部分)

服务器不走 TLS,而是在**应用层**用国密三件套自建加密信道。前端要自己实现这一层。**这一层绕不过去**——曾经用来先跑 UI 的明文 dev 通道已经移除(§4.5),现在登录、ws、需身份的 REST 全都走加密。但它不难走:后端生成的测试向量(§4.1 末)逐条守着填充/字节序/域字节这些坑,本仓的 TS 实现是照着它写出来的。

### 4.1 你需要的三个算法

| 算法 | 用途 | 实现要点 |
|---|---|---|
| **SM4-CBC** | 对称加密 | 128-bit 密钥;**PKCS#7 填充**(数据恰为 16 字节整数倍时,额外补一整块 16 个 `0x10`) |
| **SM3** | 哈希 | 标准 GB/T 32905,任何标准实现皆可 |
| **HMAC-SM3** | 消息认证 | **标准 HMAC 构造**:块长 64 字节,key 超长先 SM3 收缩,补零到 64,ipad=`0x36`/opad=`0x5C`,`SM3(opad‖SM3(ipad‖msg))` |

还有一个"密钥派生",其实非常简单:

```
KDF_sm3(input, n) = SM3(input) 的前 n 字节
```

Python 参考实现:算法本体在 [`lib/ttxsgm/ttxsgm/`](../lib/ttxsgm/ttxsgm/)(`sm3.py`/`sm4.py`),信道封装在 [`service/app/auth/channel.py`](../service/app/auth/channel.py)。

**已知答案测试向量:[`crypto-test-vectors.json`](crypto-test-vectors.json)(就在本目录)**——从后端同一套原语生成,覆盖 SM3/SM4(含填充边界 0/15/16/17/33 字节)/HMAC(含超长 key)/多组 KDF 域/完整 ws 帧与 REST 信封/双向登录认证信封。**先让你的 TS 实现把这份向量逐字节跑绿,再连真服务器**——向量过了,填充/字节序/域字节这类互通坑就已排除;剩下的端到端验证就是用 dev 口令真登录一次(§7)。该文件由后端生成、有测试守门,勿手改。

### 4.2 两把钥匙

| 密钥 | 从哪来 | 干什么 |
|---|---|---|
| **`K_user`** | 管理员私下发给用户，首次登录时输入。浏览器在登录成功后默认按账号保存在 `localStorage`，登录页和设置页可清除。应用不保存密码。 | 验证并加密登录请求和响应 |
| **`session_token`** | 登录响应里下发(32 字节) | 登录后一切流量的密钥源;**只放内存**,刷新页面就重新登录 |

`K_user` 通常每 90 天轮换一次。登录响应中的 `rotate: true` 表示此次登录使用上一代密钥。大厅和设置页会提醒用户领取新密钥，下次登录选择“换一把 K_user 密钥”，登录成功后替换原记录。旧版缓存迁移方式见[传输层说明](docs/transport.md)。

### 4.3 登录握手

使用 [envelopes.ts](src/transport/envelopes.ts) 的 `loginRequest` 创建 `POST /user/login` 请求，发送 `{name, frame}`。响应 `{frame}` 必须通过该次请求返回的 `open` 校验。请求和响应分别使用 `K_user` 派生的两个方向的认证信封。服务端在签发前复核登录账号与密码，浏览器在接受会话前核对账号、协议、角色、时效、随机数和请求摘要。

首次通过验证的 REST 请求或 WebSocket 握手激活待确认会话。确认期为 60 秒。过期或撤销会话后服务器主动关闭连接。升级时同时更新服务端和客户端并重新登录，字段及互通测试详见[传输层](docs/transport.md)。

**服务器主动关连接的三个码,处置完全不同**(0087 定齐):

| close code | 什么意思 | 你该做什么 |
|---|---|---|
| **4400** | 帧伪造 / 重放 / 损坏(`FrameError`)| 别重连去撞。查密钥域(ws 用 0x01/0x02)、查 seq 有没有回退 |
| **4401** | 握手鉴权失败;活连接撞上会话 `exp`;**或会话被吊销**(自己登出 / 在别处改了密码,0097)| 重新登录换会话。三种来源同码,客户端不必区分 |
| **4409** | **同账号的新连接接管了你这条**(顶替)| **绝不自动重连**。会话本身还有效,但这条连接已让位——一重连就把对方顶掉,对方再重连,两边无限互顶(实测 6 秒 6 轮)。提示用户"账号在别处登录" |

其余关闭码(1000/1006 等)都按普通掉线处理:退避重连,重连后 `state_snapshot` 会补齐一切。

登录失败**永远是 401,不告诉你具体原因**(账号不存在/密码错/包重放都长一样)——这是防探测的设计,前端文案统一"登录失败"就好。重试时必须换新的 `client_nonce` 和 `ts`。

### 4.4 登录之后:两套派生密钥,两种信封

用 `session_token`(hex 解回 32 字节)派生密钥,**ws 和 REST 各一套,不能混用**:

```
ws:    enc_key = KDF_sm3(token‖0x01, 16)    mac_key = KDF_sm3(token‖0x02, 32)
REST:  enc_key = KDF_sm3(token‖0x03, 16)    mac_key = KDF_sm3(token‖0x04, 32)
```

每次连接 `ws://<host>/ws?sid=<session_id>` 先完成 [WS 持钥握手](../service/docs/ws-handshake.md)。浏览器和脚本都要验证服务端确认后才能发命令。握手不占用业务帧序号。

**WS 二进制业务帧**

```
帧 = iv(16B) ‖ ct ‖ mac(32B)
  ct  = SM4_CBC(enc_key, iv, seq(8字节大端) ‖ 明文JSON)
  mac = HMAC_SM3(mac_key, iv ‖ ct)
```

- **发**:seq 从 1 开始每帧 +1;IV 每帧新随机。
- **收**:**先验 mac,验过才解密**,再检查 seq 比上一帧大。
- **seq 按会话计,不按连接计**:断线重连(同一个 `session_id`)后,seq **接着之前的数**继续,不要归零——归零会被服务器当重放拒掉。只有重新登录(新 session)才重置。
- 解出来的明文就是普通的 `ServerMessage` JSON——加密只是外壳,你的消息分发逻辑和明文通道完全一样。

**REST 信封**

会话端点请求 `POST {sid, frame}`，成功响应 `{frame}`。受保护的内层为 `{protocol, role, route, sid, data}`。协议为 `rest-v1`，请求角色为 `client`，响应角色为 `server`。路由包含方法与完整路径，例如 `POST /user/me`。无参请求带 `data={}`。

调用 `postSealed` 时保存当前会话对象与序号。回包必须匹配原会话、路由和精确序号。并发允许乱序返回。重试重新取序号，涉及钱包的写请求遵循第 6 节业务编号约定。

### 4.5 曾经的开发期捷径:明文通道(**已移除**)

后端一度开着一个不加密的 dev ws 端点 `/dev/ws?nick=`,用来在加密层写完之前先跑通牌局 UI。**它已经没有了**(0086):前端加解密早已落地(29/29 向量 + 三条冒烟 + 浏览器用例全走加密),既定的退役条件满足,而它无鉴权——握手只看 `?nick=` 是不是 dev 用户名,谁连上都能冒充那个身份。

所以现在**只有一条路**:`POST /user/login` 换会话 → 连 `/ws?sid=`,逐帧加密。加密层不再是可以推后的一步,§4.1–4.4 必须先跑通。好消息是这一层有后端生成的测试向量(`crypto-test-vectors.json`)逐条守着,不用靠猜。

## 5. ws 协议怎么用

类型全部在 [`src/types/wire.gen.ts`](src/types/wire.gen.ts)——它是后端自动生成的,**只 import 不手改**(后端有测试保证它和服务器实现永远一致)。五条铁律:

1. 每条消息带 `type` 字段,是可辨识联合:`switch (msg.type)` 分发,TS 自动收窄类型。
2. 遇到不认识的 `type` **静默忽略**(后端会加新消息,这是向后兼容的关键)。
3. 字段全是 `snake_case`,别转驼峰(转了和生成类型对不上)。
4. **你发的消息里没有"我是谁"**——身份由连接决定,报文只有动作参数。
5. 枚举值用生成的字面量(`"ready_to_play"`、`"fold"`),别写裸字符串。

一手牌的消息流(简版,完整时序见 [协议指南 §5](../service/docs/wire-protocol-guide.md)):

```
start_hand 后你会收到:
  hand_started(谁在玩、庄位、盲注)→ hole_cards(私发,你的两张牌)
  → hand_status_changed(街推进,翻公共牌)⇄ player_acted(每次有人动)
  → hand_show_down(摊牌，揭示完整亮牌者的牌)→ hand_ended(结算，`stacks` 带各参与者结算后的座位筹码)
```

**几个最容易理解错的语义**:

- `acting_position` 是 `players[]` 数组的**下标**,不是座位号。"轮到谁" = `players[acting_position]`,他坐哪 = `.seat_position`。
- `player_action` 必须回传本次操作看到的 `turn_id`，取自 `state_snapshot`、`hand_started` 或 `player_acted`。`bet_amount` 是本街目标总额。跟注设成当前 `last_bet`，加注设成更大的数，全下设成本街已投入额与剩余筹码之和。
- `buy_in.expected_points` 是确认时的座位筹码，首次默认 0。回合或座位余额已经变化时，服务器会拒绝旧请求。[协议指南](../service/docs/wire-protocol-guide.md#回合校验与重复操作)列出了相应错误码和重连计时字段。
- 自己的底牌来自私发的 `hole_cards` 或快照的 `your_hole_cards`。对手默认显示牌背。主动亮牌按 `cards_shown` 逐张显示，7-2 奖励由 `seven_deuce_bounty` 公开。
- 普通摊牌按 `hand_show_down.first_to_show` 标出先亮者，再展示 `reveals` 中其他公开的两张牌和结算。河牌最后一次下注或加注被跟注的人先亮。河牌全过时，从庄家左侧顺时针找第一位未弃牌者。全下和旧服务没有首亮者时一起显示。亮出的牌留到下一手开始。详见[结算实现](../service/app/core/handlers/settlement.py)。
- **开局的底池不是 0**:`hand_started.pot` 就是已下的盲注之和;紧跟着的 `hand_status_changed{status:"pre_flop"}` 带的也是**盲注已在桌上**的下注态(`last_bet` = 大盲、`players[].bet_amount` 是各家的盲)。**别自己推「换街了所以清零」**——那条推断在开局这条上是错的,照着推会让整轮 preflop 的"跟注"发成 `bet_amount: 0` 而被 `ILLEGAL_ACTION` 拒(0087 实测)。每条 `hand_status_changed` 都自带本街的 `last_bet` 与 `players[]`,照抄即可。
- **座位筹码别自己记账。** 手内的实时筹码逐街来自 `hand_status_changed.players[]`,每次行动由 `player_acted.points`(只有行动者本人的)更新,座位卡片显示按「在手取 `players[].points`,不在手取 `seats[].points`」合并——这正是服务器快照 `seats[].points` 自己的口径。手尾的结算值由 `hand_ended.stacks` 直接给(各参与者结算后的座位筹码,含本手离桌者——他的 `user_left` 随后就到),**别拿 winnings/refunds 去加**:那是在复算结算的记账,而且相对开局前的座位值根本不成立(差了投进池子的部分)。0106 之前 `hand_ended` 不带这个数,座位数字从入座起一动不动(BUG-20)。
- **加注下限用 `min_raise_to`,别自己算。** 规则是 `last_bet + max(last_raise_size, BB)`,但 `last_raise_size` 不上 wire——服务器直接把**下限本身**告诉你(`hand_started` / `hand_status_changed` / `player_acted` / `state_snapshot` 都带)。它和服务端校验用的是同一个数。**all-in 例外**:筹码不够时把 `bet_amount` 设成自己的全部,低于下限也合法。
- **`state_snapshot.free_entry_vote`**:进行中的免盲投票公开态(候选 / 合格投票人 / 已同意),没有投票时为 `null`。重连和顶替**只发快照、不重发投票事件**,所以面板要从这里恢复。另外投票人集合会变(有人离场、有人重连后重新 Ready),每次变都会补一条 `free_entry_vote_updated`——**照收**,别拿开票那一刻的名单一直用。
- `user_status_changed` 带一个 `new_here`:该座位下一手**是否仍需付一个大盲才能入局**(防躲盲,新人和错过上一手的人都算),未就座时为 `null`。**别自己推**——它在一手开始时由服务器重标(被发牌的人清掉,没被发牌的人重新标上),重标时服务器会补发这条消息给你,值真的变了才发,所以稳态牌桌上一手一条都不会来。免盲投票的候选就是当前 `new_here` 的座位。
- 房间只支持表情包。入座后发送 `send_emote{emote}`，收到 `emote_shown{nickname, emote}` 时在对应座位展示。只发送图片 ID，限速、校验、广播均由服务器负责，见[消息协议](../service/docs/messaging.md)。
- **私信已读游标只前进,而且不会超过服务器此刻**(`dm_mark_read.read_through`)。往回送一个更早的值服务器不采纳,送一个未来的值会被钳到「现在」——两种都**不报错**,因为游标是幂等的进度上报、不是命令。所以 `dm_read` 回执里的 `read_through` **可能小于你送的值**:那是服务器实际采纳的进度,以它为准,别拿自己送出去的那个数当真相。带时区偏移的时间戳也没问题(服务器统一换算成 UTC),照抄 `dm_delivered.created_at` 最省事。
- 一对一私信可使用 `EMOJI_CATALOG` 渲染 `[code]` 文本标记，后端原样传输。
- `error` 消息只回给你,带机器码 `code`(如 `NOT_YOUR_TURN`)和调试用的 `detail`。**按 `code` 映射你自己的中文文案,`detail` 别直接给玩家看**。
- **你可能因为「读得太慢」被服务器主动断开。** 每条连接的出站队列是有界的,你迟迟不收(页面卡住、标签页被冻结、网络单向拥塞)就会把它灌满;满了服务器就丢弃这条连接——**关掉 ws + 按断线处理**(在座的话保留座位与筹码,直到占座窗口到期)。你看到的就是一次普通掉线,照常退避重连即可:重连后 `state_snapshot` 会把落下的全部补回来,服务器不做增量补发。别当成协议错误去查密钥或 seq。(0083 之前服务器只是停止给你发消息、并不关连接,那才是真正难查的现象。)

## 6. REST 接口一览

**除登录外,每一个端点都走 §4.4 的 REST 信封**——`POST` + `{sid, frame}`,内层是参数 JSON,响应也是信封。
「解密即认证」:没有有效会话就拿不到任何数据,`POST /user/login` 是唯一暴露在外的入口。

> **0094 之前 `/lobby/rooms`、`/leaderboard`、`/hands` 是明文 `GET`,现在不是了。** 还照旧发 GET 会得 **405**;
> 发了 POST 但信封不过(sid 不识/过期、MAC 坏、seq 重放)统一 **401**,不告诉你是哪一种。

| 端点 | 内层请求 → 响应 | 说明 |
|---|---|---|
| `POST /lobby/rooms` | `{}` → `{rooms: [...]}` | 每桌最多 9 席，观战不占座。大厅页轮询 |
| `POST /leaderboard` | `{period?, month?, metric?, order?, limit?, full?}` | 账户余额、已结算桌额、总余额和充值排行，全服合计不受分页影响 |
| `POST /leaderboard/stats` | 同上，可选 `position`、`report_progress` | [公开牌桌总榜和月榜](../service/docs/rest.md#公开排行榜)，不含未公开底牌及其推导数据 |
| `POST /leaderboard/credits` | `{period?, month?, before?, limit?}` | 已入账记录，开服初始发放不计入充值 |
| `POST /hands` | `{room?, user?, before?, limit?}` → `{hands: [...]}` | 手牌历史(新→旧);游标分页,`before` 传上一页最后一条的 `id`;只返回本人的底牌和他人实际亮出的部分 |
| `POST /user/me` | `{}` → `{name, nickname, points, is_admin, operation_mode}` | 个人资料。管理员权限由服务端按账号名判断 |
| `POST /media/library` | `{}` → `{avatars, avatar, emotes, favorites, quota}` | 当前账号可见的头像、共享表情、个人收藏和上传限额 |
| `POST /media/read` | `{id}` → `{id, data}` | 单张静态 WebP，数据为纯 Base64 |
| `POST /media/upload` | `{kind, data}` → `{id}` | 头像用 `avatar`，公共表情用 `emote`。上传前压缩到 40 KiB 以内 |
| `POST /media/clear-avatar` | `{}` | 恢复本人的默认头像 |
| `POST /media/delete` | `{id}` | 删除本人上传的表情 |
| `POST /media/favorite` | `{id, favorite}` | 收藏或取消收藏，涵盖内置和公共表情 |
| `POST /user/password` | `{old_password, new_password}` → `{status}` | 旧密码错误返回 403。新密码应为 9–64 个字符，含英文字母和数字，常见弱密码会被拒。成功后吊销其他会话 |
| `POST /chips/wallet` | `{before?}` | 本人余额、桌上筹码、持有上限、活动提现、最近拒绝原因及最多 50 条流水。下一页用末条记录的 id |
| `POST /chips/mine` | `{}` | 本人的待批申请、发放状态、活动提现、账户余额 `points`、持有上限 `holding_limit`、剩余额度 `grant_capacity` 和 `operation_mode` |
| `POST /admin/players` | `{}` | 可直发的其他账号，包含 `in_room`、`points` 和 `grant_capacity`，按 UID 发放 |
| `POST /admin/grant` | `{uid, amount, reason, client_id}` | 直接发到其他玩家账户，保持桌额不变。自己的筹码仍走申请和审批 |
| `POST /chips/withdraw` | `{amount, client_id}` | 仅正式运营，离桌后提交，立即暂停入桌和加码 |
| `POST /admin/withdrawals` | `{}` | 查询待处理或待确认的提现 |
| `POST /admin/withdrawal` | `{id, paid, reference}` | 线下付款成功后填凭证并扣账，拒绝时填原因并解除冻结 |
| `POST /chips/confirm` | `{id}` | 本人实际收到款项后确认，恢复入桌和加码 |
| `POST /user/nickname` | `{new_nickname}` → `{status, nickname}` | **只能在大厅改**(在房间里 403);撞名 409 |
| `POST /user/logout` | `{}` → `{status}` | 登出:吊销**当前这一个**会话。别的设备不受影响 |

两种运营模式都可以在牌桌申请积分。筹码管理员可审批或向其他玩家直发。待批和发放期间可以正常入房，发放只增加账户余额。收到 `chip_request_closed` 的到账通知后重新读取账户。玩家另点“补码”才能把账户积分转到座位，局中预约在手尾生效。试运营不接受新提现申请，已有单据仍可处理和确认。

媒体接口与其他登录后接口共用 REST 信封。反向代理要覆盖 `/media/*`，请求体上限应计入 Base64 及信封十六进制编码的开销。表情发送仍走 WS 的 `send_emote`，消息只带表情编号。

**登出必须调服务器**(0097):只清本地状态不算登出——服务器上那把 `session_token` 会一直有效到 `exp` 自然到期,谁拿到都还能收发。调用顺序上注意:封包要用到当前会话,所以 `POST /user/logout` 必须在清本地会话**之前**发出。调用失败(断网等)不该卡住本地登出,那把 token 最坏也就活到自然到期。

会话被吊销后，服务端拒绝后续请求，并主动关闭所属的 WebSocket 连接。客户端收到 4401 应重新登录。

**响应都包一层对象**(`{rooms: […]}` 而不是裸数组):信封载荷统一是 JSON 对象,和请求侧「参数一律对象形」同一条规矩,也给日后加分页元信息留了位置。

**参数校验从框架挪进了端点**:`limit` 越界、`before` 不是正整数、`user` 不是字符串 → **400**(信封已验过 ⇒ 是你的 bug,不是鉴权问题)。**不会**默默把越界值截断成合法值。

REST 的请求/响应类型**没有**自动生成(和 ws 不同),按上表和后端 [`service/app/rest/`](../service/app/rest/) 的字段注释手写,别把它们加进 `wire.gen.ts`。

直接发放和提现需要每笔独立的 `client_id`。同笔请求未确认时重试复用该标识，重新生成传输信封。加码以账户和桌额之和判断持有上限，牌局赢得的筹码不受此上限约束。

## 7. 本地联调

从零把后端跑起来(含新机器 pull 后的完整步骤、连 PostgreSQL)见 [service/QUICKSTART.md](../service/QUICKSTART.md);已配好环境的话一条命令:

```bash
cd service
APP_ENV=development DEV_SEED_USERS=true .venv/bin/uvicorn app.shell.lifespan:app
```

- 开发模式显式启用 `DEV_SEED_USERS` 时才创建演示账号。浏览器改密和钱包测试使用独立临时库，参见 [开发指南](docs/dev.md)。
- 演示账号的默认口令和 K_user 见 [后端开发说明](../service/docs/dev.md)，仅用于本地开发。登录换到 `sid` 后连 `ws://127.0.0.1:8000/ws?sid=<sid>`。
- 想开两个人对打:用**不同的 dev 账号**——同一账号的另一连接通过持钥握手后会顶掉第一条连接(见 §2)。
- REST **不能**再用裸 `curl` 验了(0094 起没有明文端点):最省事的办法是照 `frontend/src/transport/rest.ts` 的 `postSealed` 走一遍,或用 `frontend/scripts/smoke-client.mjs` 的 `restCall`。

## 8. 常见坑清单(对接前扫一眼)

- ❏ ws 重连(同一会话)seq 忘了续 → 首帧就被当重放踢下线。
- ❏ SM4 填充没按 PKCS#7(尤其"整块也要再补一块"这条)→ 解密后 JSON 尾部多/少字节。
- ❏ 先解密后验 MAC → 顺序反了,必须先验 MAC。
- ❏ 拿 ws 密钥封 REST 信封 → MAC 验不过,统一 401 不告诉你原因;**反过来**(拿 REST 密钥封 ws 帧)→ 没有 401,ws 连接被**直接关闭**(close code 4400)。排障时认准现象:REST 出 401、ws 掉线,都先怀疑密钥域(0x01/0x02 vs 0x03/0x04)用混了。
- ❏ REST 401 直接弹"请重新登录" → 先换 seq 重试一次再说(可能只是重放误判)。
- ❏ 前端本地算牌局结果(能不能 check、谁赢)→ 只信服务器消息。
- ❏ 把 `acting_position` 当座位号用 → 它是 `players[]` 下标。
- ❏ `session_token` 存 localStorage → 它只准放内存(`K_user` 是有意的例外,见 §4.2)。
- ❏ 手改 `wire.gen.ts` → 下次生成就被覆盖,想改类型去改后端 `.py`。

## 9. 想深入时读什么

| 文档 | 内容 |
|---|---|
| [wire-protocol-guide.md](../service/docs/wire-protocol-guide.md) | ws 每条消息的字段/语义逐条目录、完整时序、REST 契约细节(本手册的展开版) |
| [auth.md](../service/docs/auth.md) | 加密信道的完整设计:威胁模型、密钥层级、轮换、防重放 |
| [architecture.md](../service/docs/architecture.md) | 服务器内部架构(core/shell、单写者、内存权威) |
| [rules.md](../service/docs/rules.md) | 德州扑克规则的精确定义(盲注/下注轮/边池)——UI 提示文案可参考,逻辑别搬 |
