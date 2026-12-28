# 自定义表情 / custom memes

把图片放在这个文件夹(png / gif / webp / svg,方形最好),再在 `src/utils/memes.ts` 的 `MEMES` 里加一行:

```ts
{ id: "yang-laugh", label: "杨哥笑", src: "/memes/yang-laugh.gif" },
```

id 只能用小写字母、数字、`-`、`_`,最多 32 个字符(服务器只认这种)。
