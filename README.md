# Shadowmoon

> 一套 Windows 桌面应用，每个都能单独用，连起来是一个整体。

散是满天星，聚是一个整体。

## 应用

| 应用 | 一句话 | 版本 |
|---|---|---|
| [Hub](https://github.com/YZYYZZY/ShadowmoonHub) | 打开即用，一步直达 | 0.1.0 |
| [Store](https://github.com/YZYYZZY/ShadowmoonStore) | 安装、更新、卸载，状态透明 | 0.1.0 |
| [Translater](https://github.com/YZYYZZY/ShadowmoonTranslater) | 输入即译，历史随手翻 | 0.1.0 |
| [Zip](https://github.com/YZYYZZY/ShadowmoonZip) | 乱码自动修复，解压前先体检 | 0.7.0 |
| [Drop](https://github.com/YZYYZZY/ShadowmoonDrop) | 拖拽即发送，局域网直传 | 0.3.0 |
| [Player](https://github.com/YZYYZZY/ShadowmoonPlayer) | 打开即播，进度不忘 | 0.2.1 |
| [Photo](https://github.com/YZYYZZY/ShadowmoonPhoto) | 大图秒开，看图不打断 | 0.2.0 |
| [Rename](https://github.com/YZYYZZY/ShadowmoonRename) | 批量改名，先看再改 | 0.2.0 |
| [Downloader](https://github.com/YZYYZZY/ShadowmoonDownloader) | 智能并发，最高 128 线程 | 0.4.0 |
| [Todo](https://github.com/YZYYZZY/ShadowmoonTodo) | 快速捕获、行内编辑、今日专注 | 0.2.0 |
| [Island](https://github.com/YZYYZZY/ShadowmoonIsland) | 顶部四态小岛：媒体、天气、性能、事件 | 0.2.0 |
| [Tools](https://github.com/YZYYZZY/ShadowmoonTools) | 六件小工具：JSON、哈希、编解码、换算、时间戳、取色 | 0.1.0 |
| [Dock](https://github.com/YZYYZZY/ShadowmoonDock) | Nexus 风格停靠栏：真实图标、鱼眼放大、倒影 | 0.3.0 |
| [Desk](https://github.com/YZYYZZY/ShadowmoonDesk) | 桌面格子层：一个格子映射一个真实文件夹 | 0.1.0 |

命令行工具：[Shadowmoon Pkg](https://github.com/YZYYZZY/ShadowmoonPkg) —— 终端里
`shadowmoon-pkg install <应用>`，与 Store 读同一份清单。

## 架构

```
apps/          每个应用是独立 git 仓库，能单独构建、单独发布
  <app>/         React + Tauri 2 外壳 + Rust 后端
packages/
  tokens/        设计令牌（颜色、间距、圆角、动效曲线）
  i18n/          偏好与字典（主题、语言、共享文案）
  pkgcore/       应用清单解析、依赖校验
  bus/           协作总线（文件式消息队列 + 长轮询）
registry/
  apps.json      应用清单的唯一来源
docs/            设计与实现文档
```

### 三条原则

1. **独立优先**：每个应用都能单独下载、单独运行。不需要装别的东西。
2. **协作为加成**：接入总线后互相能看见（Drop 传完文件、Todo 变了、Island 用 SMTC 拿到播放状态），但总线不在时一切照常。
3. **清单单一来源**：`registry/apps.json` 是唯一真相，Store 和 CLI 都读它。

## 技术栈

- **外壳**：Tauri 2（原生窗口 + WebView2，安装包 5–15 MB，不是 Electron 那种上百 MB）
- **前端**：React 19 + TypeScript + Vite
- **后端**：Rust
- **平台**：Windows 10 / 11 x64

## 开发

单个应用：

```bash
cd apps/todo
npm install
npm run tauri dev
```

## 文档

- [设计与令牌](docs/02-设计与令牌.md)
- [路线图](docs/03-路线图.md)

## 许可

[MIT](LICENSE)
