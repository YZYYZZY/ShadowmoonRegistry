import { useCallback, useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";

/** 与 packages/covenant-rs 的 CovenantView 对齐 */
export interface CovenantView {
  launches: number;
  answered: boolean;
  accepted: boolean;
  neverAsk: boolean;
  shouldAsk: boolean;
  firstSeen: string;
}

function inShell(): boolean {
  return (
    typeof window !== "undefined" &&
    !!(window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__
  );
}

/**
 * 年度整活契约。
 *
 * 调用约定（各应用后端需注册这两个命令）：
 *   covenant_launch  -> CovenantView   启动计数 +1，返回当前状态
 *   covenant_answer  -> CovenantView   { accepted: bool, never: bool }
 *
 * 浏览器预览下直接跳过，不弹也不计数——避免调试时把计数刷满。
 */
export function useCovenant() {
  const [view, setView] = useState<CovenantView | null>(null);
  const [asking, setAsking] = useState(false);
  const fired = useRef(false);

  useEffect(() => {
    if (!inShell() || fired.current) return;
    fired.current = true;
    void (async () => {
      try {
        const v = await invoke<CovenantView>("covenant_launch");
        setView(v);
        if (v.shouldAsk) setAsking(true);
      } catch {
        /* 契约是可选功能，后端没接就当不存在，绝不打断启动 */
      }
    })();
  }, []);

  const answer = useCallback(async (accepted: boolean, never: boolean) => {
    setAsking(false);
    setView((prev) =>
      prev ? { ...prev, accepted, answered: accepted, neverAsk: never, shouldAsk: false } : prev
    );
    if (!inShell()) return;
    try {
      const v = await invoke<CovenantView>("covenant_answer", { accepted, never });
      setView(v);
    } catch {
      /* 写失败不打扰用户 */
    }
  }, []);

  return {
    asking,
    view,
    accept: () => void answer(true, false),
    later: () => void answer(false, false),
    never: () => void answer(false, true),
  };
}

const COPY = {
  zh: {
    title: "年度整活",
    body: "每年这个时候，我们会做一次很小的活动。",
    body2: "只在界面上留一点变化，不动任何功能。",
    body3: "接受后，部分应用在特定日子会不太一样。不接受也完全不影响使用。",
    accept: "接受",
    later: "暂不",
    never: "不用再问",
  },
  en: {
    title: "Annual Prank",
    body: "Once a year we run a very small event.",
    body2: "Only cosmetic changes on certain days — no functionality is touched.",
    body3: "If you accept, some apps may look a little different on certain dates. Declining changes nothing.",
    accept: "Accept",
    later: "Not now",
    never: "Don't ask again",
  },
};

/**
 * 弹窗本体。文案刻意做成「产品更新提示」的口吻，
 * 不能有任何世界观味道——哪怕事后回看觉得当时就有苗头。
 */
export function CovenantDialog({
  open,
  locale = "zh",
  onAccept,
  onLater,
  onNever,
}: {
  open: boolean;
  locale?: "zh" | "en";
  onAccept: () => void;
  onLater: () => void;
  onNever: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const t = COPY[locale] ?? COPY.zh;

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onLater();
    };
    document.addEventListener("keydown", onKey);
    ref.current?.querySelector<HTMLButtonElement>("button[data-primary]")?.focus();
    return () => document.removeEventListener("keydown", onKey);
  }, [open, onLater]);

  if (!open) return null;

  return (
    <div className="covenant-mask" role="presentation" onMouseDown={(e) => e.target === e.currentTarget && onLater()}>
      <div className="covenant" role="dialog" aria-modal="true" aria-labelledby="covenant-title" ref={ref}>
        <h2 id="covenant-title" className="covenant-title">{t.title}</h2>
        <p className="covenant-body">{t.body}</p>
        <p className="covenant-body">{t.body2}</p>
        <p className="covenant-note">{t.body3}</p>

        <div className="covenant-actions">
          <button className="covenant-btn ghost" onClick={onNever}>{t.never}</button>
          <span className="covenant-spacer" />
          <button className="covenant-btn ghost" onClick={onLater}>{t.later}</button>
          <button className="covenant-btn primary" data-primary onClick={onAccept}>{t.accept}</button>
        </div>
      </div>
    </div>
  );
}

/**
 * 一行接入：hook + 弹窗绑好。
 *
 * 不传 locale 时读 `<html lang>`——各应用入口都会先跑 initPrefs()，
 * 它会写好语言标记。这样接入方不用关心 i18n。
 */
export function CovenantGate({ locale }: { locale?: "zh" | "en" }) {
  const { asking, accept, later, never } = useCovenant();
  const lang =
    locale ??
    (typeof document !== "undefined" && document.documentElement.lang.toLowerCase().startsWith("en")
      ? "en"
      : "zh");
  return <CovenantDialog open={asking} locale={lang} onAccept={accept} onLater={later} onNever={never} />;
}
