/**
 * 年度整活契约 · 弹窗（纯 DOM 实现）
 *
 * 为什么不用 React：
 * 这个组件在 packages/ 下，被 15 个应用共用。如果它 import React，
 * 每个应用会从各自的 node_modules 解析出**不同副本**，
 * 一份组件用 A 副本的 hooks、渲染树来自 B 副本 → dispatcher 为 null →
 * `Cannot read properties of null (reading 'useState')`，整页白屏。
 *
 * 弹窗本身就是独立浮层，不进 React 树也不会失去什么。
 * 这样各应用只需要在入口调一次 mountCovenant()，零配置、零冲突。
 */

import { invoke } from "@tauri-apps/api/core";

export interface CovenantView {
  launches: number;
  answered: boolean;
  accepted: boolean;
  neverAsk: boolean;
  shouldAsk: boolean;
  firstSeen: string;
}

const COPY = {
  zh: {
    title: "年度整活",
    body: ["每年这个时候，我们会做一次很小的活动。", "只在界面上留一点变化，不动任何功能。"],
    note: "接受后，部分应用在特定日子会不太一样。不接受也完全不影响使用。",
    accept: "接受",
    later: "暂不",
    never: "不用再问",
  },
  en: {
    title: "Annual Prank",
    body: ["Once a year we run a very small event.", "Only cosmetic changes — no functionality is touched."],
    note: "If you accept, some apps may look a little different on certain dates. Declining changes nothing.",
    accept: "Accept",
    later: "Not now",
    never: "Don't ask again",
  },
};

function inShell(): boolean {
  return (
    typeof window !== "undefined" &&
    !!(window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__
  );
}

function currentLocale(): "zh" | "en" {
  const lang = typeof document !== "undefined" ? document.documentElement.lang : "";
  return lang.toLowerCase().startsWith("en") ? "en" : "zh";
}

function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  text?: string
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

/** 建弹窗并等用户作答。返回 true 表示接受 */
function showDialog(): Promise<boolean> {
  return new Promise((resolve) => {
    const t = COPY[currentLocale()];

    const mask = el("div", "covenant-mask");
    const card = el("div", "covenant");
    card.setAttribute("role", "dialog");
    card.setAttribute("aria-modal", "true");

    const title = el("h2", "covenant-title", t.title);
    title.id = "covenant-title";
    card.setAttribute("aria-labelledby", "covenant-title");
    card.append(title);

    for (const line of t.body) card.append(el("p", "covenant-body", line));
    card.append(el("p", "covenant-note", t.note));

    const actions = el("div", "covenant-actions");
    const btnNever = el("button", "covenant-btn ghost", t.never);
    const spacer = el("span", "covenant-spacer");
    const btnLater = el("button", "covenant-btn ghost", t.later);
    const btnAccept = el("button", "covenant-btn primary", t.accept);
    btnAccept.dataset.primary = "1";
    actions.append(btnNever, spacer, btnLater, btnAccept);
    card.append(actions);
    mask.append(card);

    const close = (accepted: boolean, never: boolean) => {
      document.removeEventListener("keydown", onKey);
      mask.remove();
      void invoke("covenant_answer", { accepted, never }).catch(() => undefined);
      resolve(accepted);
    };

    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") close(false, false);
    };

    btnAccept.addEventListener("click", () => close(true, false));
    btnLater.addEventListener("click", () => close(false, false));
    btnNever.addEventListener("click", () => close(false, true));
    mask.addEventListener("mousedown", (e) => {
      if (e.target === mask) close(false, false);
    });
    document.addEventListener("keydown", onKey);

    document.body.append(mask);
    btnAccept.focus();
  });
}

/**
 * 挂载契约。在应用入口调一次即可。
 *
 * 浏览器预览下直接跳过：不弹、也不计数——避免调试时把启动次数刷满。
 * 任何异常都吞掉：契约是可选功能，绝不能打断应用启动。
 */
export async function mountCovenant(): Promise<void> {
  if (!inShell()) return;
  try {
    const view = await invoke<CovenantView>("covenant_launch");
    if (!view.shouldAsk) return;
    await showDialog();
  } catch {
    /* 后端没接、日志写失败等，一律静默 */
  }
}
