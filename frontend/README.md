# 智能旅游助手前端

Vue 3 + TypeScript + Vite 前端。P00—P06 页面与评测页已实现；`npm run lint` 与 `npm run build` 均应通过。

使用 Node.js 24 与 npm，具体依赖版本由 `package-lock.json` 锁定。在本目录运行：

```powershell
npm.cmd ci
npm.cmd run dev
```

开发地址为 http://127.0.0.1:5173，`/api` 请求代理到 http://127.0.0.1:8000，保留请求来源供后端 CSRF 校验。联调前启动 FastAPI 和 Worker。

```powershell
npm.cmd run generate:api
npm.cmd run lint
npm.cmd run build
```

接口类型从根目录 `docs/openapi.yaml` 生成，不手工修改 `src/api/generated/schema.d.ts`。新增接口先修改契约再重新生成类型。

已接入登录注册、历史、需求确认、任务进度、行程详情、按天编辑与 Markdown 导出。生成、编辑与导出需要启动 Worker。当前验证命令包含 ESLint 与 TypeScript 构建检查。

可在前端本地环境文件 `.env.local` 中设定独立的浏览器展示 Key `VITE_AMAP_JS_KEY`。未配置或地图加载失败时，详情页仍展示地点与地址。

模型与高德 Web 服务密钥只能放在项目根目录 `.env` 中供后端读取。未来浏览器地图使用独立展示 Key，不得复用后端 Key。
