/*
 * Shadowmoon 偏好内核 · v0.4
 * 两个应用共用：黑夜/白昼主题、中英语言、本地持久化、宿主共享、文案翻译。
 * 这里刻意不依赖 React，也不 import 任何 npm 包，避免跨应用构建时的模块解析问题。
 */

export type Locale = "zh" | "en";
export type ThemeMode = "dark" | "light" | "system";
export type ResolvedTheme = "dark" | "light";

export interface Prefs {
  theme: ThemeMode;
  locale: Locale;
}

export type Dict = Record<string, string>;
export type Vars = Record<string, string | number>;

const STORAGE_KEY = "shadowmoon.prefs.v1";
const DEFAULT_PREFS: Prefs = { theme: "dark", locale: "zh" };

interface TauriInternals {
  invoke: (cmd: string, args?: Record<string, unknown>) => Promise<unknown>;
}

function tauri(): TauriInternals | null {
  if (typeof window === "undefined") return null;
  const internals = (window as unknown as { __TAURI_INTERNALS__?: TauriInternals })
    .__TAURI_INTERNALS__;
  return internals && typeof internals.invoke === "function" ? internals : null;
}

async function hostInvoke<T>(cmd: string, args?: Record<string, unknown>): Promise<T | null> {
  const api = tauri();
  if (!api) return null;
  try {
    return (await api.invoke(cmd, args)) as T;
  } catch {
    // 旧版本外壳没有这两个命令时静默降级为纯本地偏好
    return null;
  }
}

export function sanitize(value: Partial<Prefs> | null | undefined): Prefs {
  return {
    theme:
      value?.theme === "light" || value?.theme === "system" || value?.theme === "dark"
        ? value.theme
        : DEFAULT_PREFS.theme,
    locale: value?.locale === "en" || value?.locale === "zh" ? value.locale : DEFAULT_PREFS.locale,
  };
}

function detectLocale(): Locale {
  if (typeof navigator === "undefined") return DEFAULT_PREFS.locale;
  return navigator.language.toLowerCase().startsWith("en") ? "en" : "zh";
}

function readStored(): Prefs {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw) return sanitize(JSON.parse(raw) as Partial<Prefs>);
  } catch {
    /* 存储不可用时用默认值 */
  }
  return { ...DEFAULT_PREFS, locale: detectLocale() };
}

function writeStored(p: Prefs): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(p));
  } catch {
    /* 忽略 */
  }
}

let state: Prefs = readStored();
const listeners = new Set<() => void>();
let mediaQuery: MediaQueryList | null = null;

export function getPrefs(): Prefs {
  return state;
}

export function subscribe(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

function emit(): void {
  for (const fn of listeners) fn();
}

export function systemTheme(): ResolvedTheme {
  if (typeof window === "undefined" || !window.matchMedia) return "dark";
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function resolvedTheme(mode: ThemeMode = state.theme): ResolvedTheme {
  return mode === "system" ? systemTheme() : mode;
}

/** 把偏好写到 DOM 根节点：主题属性、语言标记、原生控件配色。 */
export function applyPrefs(p: Prefs = state): void {
  if (typeof document === "undefined") return;
  const root = document.documentElement;
  const theme = resolvedTheme(p.theme);
  root.dataset.theme = theme;
  root.dataset.themeMode = p.theme;
  root.lang = p.locale === "zh" ? "zh-CN" : "en";
  root.style.colorScheme = theme;
}

/** 从桌面外壳拉取共享偏好（Hub 与 Store 共用一份 prefs.json）。 */
export async function pullFromHost(): Promise<void> {
  const remote = await hostInvoke<Partial<Prefs> | null>("prefs_get");
  if (!remote || (remote.theme == null && remote.locale == null)) return;
  const next = sanitize(remote);
  if (next.theme === state.theme && next.locale === state.locale) return;
  state = next;
  writeStored(state);
  applyPrefs();
  emit();
}

/** 更新偏好：本地立即生效，同时异步写入共享文件。 */
export function setPrefs(patch: Partial<Prefs>): void {
  const next = sanitize({ ...state, ...patch });
  if (next.theme === state.theme && next.locale === state.locale) return;
  state = next;
  writeStored(state);
  applyPrefs();
  emit();
  void hostInvoke("prefs_set", { prefs: state });
}

export function setTheme(theme: ThemeMode): void {
  setPrefs({ theme });
}

export function setLocale(locale: Locale): void {
  setPrefs({ locale });
}

export function initPrefs(): void {
  applyPrefs();
  if (typeof window === "undefined") return;

  if (window.matchMedia) {
    mediaQuery = window.matchMedia("(prefers-color-scheme: dark)");
    mediaQuery.addEventListener("change", () => {
      if (state.theme === "system") {
        applyPrefs();
        emit();
      }
    });
  }
  window.addEventListener("storage", (e) => {
    if (e.key !== STORAGE_KEY) return;
    state = readStored();
    applyPrefs();
    emit();
  });
  window.addEventListener("focus", () => void pullFromHost());
  void pullFromHost();
}

/* ================= 文案 ================= */

/**
 * 以中文原文为 key 的翻译：中文模式原样返回，英文模式查字典。
 * 变量用 {name} 占位，中英文共用同一套参数。
 */
export function translate(zh: string, vars: Vars | undefined, locale: Locale, dict: Dict): string {
  let out = locale === "en" ? dict[zh] ?? zh : zh;
  if (vars) {
    for (const key of Object.keys(vars)) {
      out = out.split(`{${key}}`).join(String(vars[key]));
    }
  }
  return out;
}

let dynamicDict: Dict | null = null;
let dynamicPairs: Array<[string, string]> = [];

/**
 * 翻译运行时拼接的字符串（多数来自 Rust 后端的错误消息）。
 * 按 key 长度降序做子串替换，长句优先，避免短词先被替换掉。
 */
export function translateDynamic(text: string, locale: Locale, dict: Dict): string {
  if (locale === "zh" || !/[\u4e00-\u9fff]/.test(text)) return text;
  if (dynamicDict !== dict) {
    dynamicDict = dict;
    dynamicPairs = Object.entries(dict)
      .filter(([k, v]) => k.length >= 2 && !k.includes("{") && /[\u4e00-\u9fff]/.test(k) && v)
      .sort((a, b) => b[0].length - a[0].length);
  }
  let out = text;
  for (const [zh, en] of dynamicPairs) out = out.split(zh).join(en);
  return out;
}

/** 日期 / 时间格式化使用的区域标记。 */
export function localeTag(locale: Locale): string {
  return locale === "zh" ? "zh-CN" : "en-US";
}

/* ================= 共享字典 ================= */
/* key 一律是中文原文，值是英文。带 {var} 的条目同时用于中英文插值。 */

export const COMMON_EN: Dict = {
  // 通用状态与按钮
  "提示": "Notice",
  "失败": "Error",
  "关闭提示": "Dismiss",
  "设置": "Settings",
  "最小化": "Minimize",
  "最大化": "Maximize",
  "还原": "Restore",
  "关闭": "Close",
  "刷新": "Refresh",
  "取消": "Cancel",
  "读取中…": "Loading…",
  "搜索": "Search",
  "选择": "Navigate",
  "启动": "Launch",
  "清空": "Clear",
  "打开": "Open",
  "安装": "Install",
  "卸载": "Uninstall",
  "升级": "Upgrade",
  "已安装": "Installed",
  "未安装": "Not installed",
  "可安装": "Available",
  "未就绪": "Not ready",
  "可升级": "Upgrade available",
  "异常": "Error",
  "本地": "Local",
  "待接入": "Planned",
  "运行中": "Running",
  "文件": "File",
  "文件夹": "Folder",
  "应用": "Apps",
  "协作": "Co-op",
  "总线": "Bus",
  "本机宿主": "Hosting here",
  "已连接": "Connected",
  "未启动": "Not running",
  "端口": "Port",
  "在线应用": "Online apps",
  "最近事件": "Recent events",
  "还没有应用连上来": "No app has joined yet",
  "暂无事件": "No events yet",
  "启动台": "Launcher",
  "总线宿主": "Bus host",
  "文件传输": "Transfer",
  "串流": "Stream",
  "解压": "Extract",
  "翻译": "Translate",
  "下载": "Download",
  "节点探测": "Probe",
  "媒体": "Media",
  "待办": "Todo",
  "探测": "Ping",
  "过滤": "Filter",
  "已响应": "Responded",
  "无响应": "No response",
  "其他": "Other",
  "全部": "All",
  "核心": "Core",
  "状态": "Status",
  "入口": "Entry",
  "能力": "Capabilities",
  "来源": "Source",
  "最新": "Latest",
  "版本": "Version",
  "大小": "Size",
  "占用": "Size",
  "注册表": "Registry",
  "安装位置": "Location",
  "已选": "Selected",
  "处理中…": "Working…",
  "安装中…": "Installing…",
  "更新中…": "Updating…",
  "扫描中…": "Scanning…",
  "未知发布者": "Unknown publisher",
  "没有匹配的应用": "No matching apps",
  "没有匹配的程序": "No matching programs",
  "选择一个应用": "Select an app",
  "选择一个程序": "Select a program",
  "选择一个包": "Select a package",
  "没有扫描到残留": "No leftovers found",
  "没有搜索结果": "No results",
  "移入隔离区": "Move to quarantine",
  "官方卸载": "Official uninstall",
  "强力卸载": "Force uninstall",
  "确认卸载": "Confirm uninstall",
  "确认运行卸载程序": "Confirm running uninstaller",
  "已清空最近使用": "Recent apps cleared",
  "全部更新": "Update all",

  // 预览模式与错误前缀
  "预览模式：窗口控制仅在桌面外壳可用": "Preview mode: window controls need the desktop shell",
  "预览模式：仅桌面外壳可用": "Preview mode: desktop shell only",
  "预览模式：桌面外壳未运行，无法启动应用": "Preview mode: cannot launch apps without the desktop shell",
  "预览模式：请用桌面外壳安装": "Preview mode: install from the desktop shell",
  "预览模式：请用桌面外壳更新": "Preview mode: update from the desktop shell",
  "预览模式：请用桌面外壳卸载": "Preview mode: uninstall from the desktop shell",
  "预览模式：请用桌面外壳打开": "Preview mode: open from the desktop shell",
  "预览模式：请用桌面外壳扫描": "Preview mode: scan from the desktop shell",
  "预览模式：请用桌面外壳访问包管理器": "Preview mode: package managers need the desktop shell",
  "预览模式：Store 仅在桌面外壳可用": "Preview mode: Store needs the desktop shell",
  "预览模式：开机启动仅在桌面外壳可用": "Preview mode: autostart needs the desktop shell",
  "窗口操作失败：{msg}": "Window action failed: {msg}",
  "设置失败：{msg}": "Could not save setting: {msg}",
  "启动失败：{msg}": "Could not launch: {msg}",
  "打开失败：{msg}": "Could not open: {msg}",
  "安装失败：{msg}": "Install failed: {msg}",
  "更新失败：{msg}": "Update failed: {msg}",
  "卸载失败：{msg}": "Uninstall failed: {msg}",
  "批量更新失败：{msg}": "Bulk update failed: {msg}",
  "扫描失败：{msg}": "Scan failed: {msg}",
  "清理失败：{msg}": "Cleanup failed: {msg}",
  "读取安装状态失败：{msg}": "Could not read install state: {msg}",
  "读取已安装程序失败：{msg}": "Could not read installed programs: {msg}",
  "读取历史失败：{msg}": "Could not read history: {msg}",
  "读取使用时间失败：{msg}": "Could not read usage: {msg}",
  "读取包管理器失败：{msg}": "Could not read package sources: {msg}",
  "读取 {source} 失败：{msg}": "Could not read {source}: {msg}",
  "无法启动卸载：{msg}": "Could not start uninstaller: {msg}",

  // registry/apps.json 中的应用描述（两个应用共用）
  "打开即用，一步直达": "Launch in one step",
  "安装、更新、卸载，状态透明": "Install, update, uninstall — every state visible",
  "拖入即解压": "Drop to extract",
  "拖拽即发送，局域网直传": "Drag to send over LAN",
  "打开即播，记忆进度": "Instant playback, remembers position",
  "大图秒开，浏览不打断": "Fast, uninterrupted photo browsing",
  "输入即译，历史随手翻": "Translate as you type, history at hand",

  // 偏好设置
  "外观": "Appearance",
  "黑夜": "Dark",
  "白昼": "Light",
  "跟随系统": "System",
  "语言": "Language",
  "外观：黑夜": "Appearance: dark",
  "外观：白昼": "Appearance: light",
  "外观：跟随系统": "Appearance: system",
  "语言：中文": "Language: Chinese",
  "语言：English": "Language: English",
  "切换到黑夜模式": "Switch to dark mode",
  "切换到白昼模式": "Switch to light mode",
  "切换到跟随系统": "Follow system theme",
  "切换语言": "Switch language",
};

/** 后端（Rust）返回的错误与说明文字，用于运行时拼接字符串的翻译。 */
export const BACKEND_EN: Dict = {
  "Windows 最近使用": "Windows Recent",
  "文件夹历史": "Folder history",
  "Hub 记录": "Hub log",
  "未找到安装包": "Installer not found",
  "未找到 feed/index.json": "feed/index.json not found",
  "该程序没有提供卸载命令": "This program provides no uninstall command",
  "删除失败，可能需要管理员权限": "Delete failed — administrator rights may be required",
  "路径不安全或不存在": "Path is unsafe or missing",
  "Windows 官方包管理器": "Windows official package manager",
  "用户级包管理器": "User-level package manager",
  "系统级包管理器": "System-level package manager",
  "卸载注册表项": "Uninstall registry key",
  "软件注册表项": "Software registry key",
  "安装目录": "Install directory",
  "用户数据": "User data",
  "快捷方式": "Shortcut",
  "导出失败": "Export failed",
  "移动失败": "Move failed",
  "复制失败：": "Copy failed: ",
  "无法打开": "Cannot open",
  "未找到": "Not found",
  "找不到": "Not found",
  "未安装": "Not installed",
  "未知源：": "Unknown source: ",
  "来源：": "Source: ",

  // Translater 后端
  "输入为空": "Empty input",
  "文本过长：最多 5000 字符": "Text too long: 5000 characters max",
  "服务返回了无法解析的内容": "The service returned unparsable content",
  "免费额度已用完": "Free quota exhausted",
  "网络请求失败：": "Network request failed: ",

  // Zip 后端
  "文件不存在": "File not found",
  "不是支持的压缩格式": "Unsupported archive format",
  "无法打开：": "Cannot open: ",
  "读取失败：": "Read failed: ",
  "创建目录失败：": "Cannot create folder: ",
  "写入失败：": "Write failed: ",
  "目录不可用：": "Folder unavailable: ",
  "压缩包路径不安全：": "Unsafe archive path: ",
  "已取消": "Cancelled",
  "没有要压缩的内容": "Nothing to compress",
  "源路径不存在：": "Source path not found: ",
  "无法创建压缩包：": "Cannot create archive: ",
  "压缩包内没有": "Not in archive: ",
  "路径不存在": "Path not found",
  "无法读取": "Cannot read",
  "条目不存在": "Entry not found",
  "这是文件夹": "This is a folder",
};
