# 内置表情 / built-in memes

玩家上传请使用设置页或牌桌的“公共表情库”。本目录仅用于随站点发布的内置资源。

新增内置图片时，把 WebP 文件放在本目录，更新服务端 `BUILTIN_EMOTES` 名单，同时在 `src/utils/memes.ts` 的 `MEMES` 里加一行。

```ts
{ id: "yang-laugh", label: "杨哥笑", src: "/memes/yang-laugh.webp" },
```

id 只能用小写字母、数字、`-`、`_`,最多 32 个字符(服务器只认这种)。
