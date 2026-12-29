/** @type {import('next').NextConfig} */
const nextConfig = {
  // 浏览器测试从 127.0.0.1 访问,而 dev server 认的是 localhost,两者是不同的源。
  // 不声明的话 Next 未来的大版本会直接拒掉 /_next/* 请求。
  allowedDevOrigins: ['127.0.0.1'],
  // The floating "N" dev badge sat on top of the table's bottom-left dock (buy-in / Ready).
  // Build and runtime errors still show in the dev overlay without it.
  devIndicators: false,
  // 首次渲染不再等待独立样式表跨网下载。构建后连同 HTML 一起核验。
  experimental: { inlineCss: true },
  images: {
    // 静态部署没有 Next 图片服务，直接请求已列入核验清单的原图。
    unoptimized: true,
    // 页面里用了 quality={90} 的图;Next 16 起未在此声明的质量档会报错,提前配好。
    qualities: [75, 90],
  },
};

module.exports = nextConfig;
