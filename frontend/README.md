### Tech stack:

- **Next.js 14** 
- **React 18** 
- **TypeScript** 
- **Tailwind CSS** 
- **Lucide React** 

### Install dependencies
```bash
npm install
```

### Start

```bash
npm run dev
```

### Type check
```bash
npm run type-check
```

### Code check

```bash
npm run lint
```

## Environment setup

Production builds use the page origin by default. A page served over HTTPS connects over HTTPS and WSS. Local HTTP development defaults to `http://localhost:8000`. To use a different API origin, set `NEXT_PUBLIC_API_URL` before building. The WebSocket URL is derived from the same value.

See [development and deployment](docs/dev.md) for account, session and media settings.

