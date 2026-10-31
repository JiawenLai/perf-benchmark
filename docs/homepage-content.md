# 首页与展示内容

当前首页入口为 `#/dashboard`，结构见 [平台首页](platform-dashboard.md)。顶部为 `p/ perf-benchmark` 品牌栏，首屏保留流动字符／推理术语背景、主标题和五个功能入口。下方“测试流水线”以一屏紧凑布局直接展示八个 Stage 的键帽入口和独立职责示意图，两个区块随内容自然收口，避免重复整屏高度造成空档；不显示任务动态或合成性能数据。

标题、背景术语、八个 Stage 的文案与文档地址由 `frontend/src/platform/homepage.config.json` 配置；菜单文字及路由位于 `frontend/src/platform/PlatformPage.tsx`。流水线入口依次为 loader、normalization、selector、executor、scheduler、metrics、saver、exporter，切换只用于介绍已有能力，不对应八次串行物化。动画在进入视口后单次播放，没有重播按钮，遵循后台暂停和减少动态效果偏好。功能页名称和返回层级位于 `frontend/src/platform/WorkbenchShell.tsx`。Docs 键帽显示名称与右上箭头，直接在新窗口打开同一使用文档地址，不经过站内中转页。

图表默认显示由 `frontend/src/display-preferences.ts` 定义，用户可直接在 `#/settings` 调整压测现场、测试结果的行列、图表、指标与统计值，无需编辑源码。保存只影响浏览器展示；运行参数来自场景 YAML，正式结果公式不受此设置影响。

场景页上传 `.yaml` 或 `.yml` 文件，最大 256 KB。上传前检查数据集、tokenizer 和模型地址在服务端可用；相对路径以配置目录为基准。若配置引用鉴权环境变量，必须在结果服务启动环境中提供。配置目录需可写，同名文件会被拒绝覆盖。浏览器不保存 YAML 内容或凭据。

开发模式保存源码后自动更新；使用静态资源的服务需执行：

```bash
cd frontend
npm run build
```

随后刷新工作台。仅前端变更无需重启后端；新增上传接口后需重启结果服务。专用模拟服务的“演示”页仅在模拟环境显示，正式服务不加载模拟任务。
