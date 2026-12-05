/**
 * 身份 · 一人一世界的地基
 *
 * 一个 UID 决定「你会看到哪一版内容」。
 * 同一条每日一言、同一条历史上的今天，不同 UID 看到的略有不同——
 * 而且永远稳定：同一 UID 每次算出来都一样。
 *
 * 为什么不用 React：这个包被所有应用共用。一旦 import React，
 * 各应用会解析出不同副本（见 covenant 那次的教训：两份实例 → dispatcher null → 白屏）。
 * 所以这里只有纯函数，谁都能调，谁都不会崩。
 *
 * 存储分两级：
 *   1. 本地 UID（未登录也能用）—— 一人一世界的起点
 *   2. 账号登录后的 UID（换个设备能找回同一个世界）
 */

const STORAGE_KEY = "shadowmoon.identity.v1";

/** 去掉容易看错的 0 O 1 I L —— UID 要能手抄、能念出来 */
const ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ";
const UID_LEN = 8;

export interface Identity {
  /** 8 位 base32，显示时带连字符：7K3M-9QX2 */
  uid: string;
  /** 用户自己起的名字，可选 */
  name?: string;
  createdAt: number;
  /** 只有登录后才有 */
  email?: string;
  /** 登录后的会话令牌（仅本地保存） */
  token?: string;
}

/* ---------------- 随机与哈希 ---------------- */

/**
 * 生成 UID。
 * 用 crypto.getRandomValues 而不是 Math.random——后者可预测，
 * 而 UID 一旦可预测，「你的世界」就能被别人算出来。
 */
export function newUid(): string {
  const bytes = new Uint8Array(UID_LEN);
  if (typeof crypto !== "undefined" && crypto.getRandomValues) {
    crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < UID_LEN; i++) bytes[i] = Math.floor(Math.random() * 256);
  }
  let out = "";
  for (let i = 0; i < UID_LEN; i++) out += ALPHABET[bytes[i] % ALPHABET.length];
  return out;
}

/** 7K3M9QX2 → 7K3M-9QX2 */
export function formatUid(uid: string): string {
  const s = uid.replace(/-/g, "").toUpperCase();
  return s.length === UID_LEN ? `${s.slice(0, 4)}-${s.slice(4)}` : s;
}

/** 7K3M-9QX2 → 7K3M9QX2 */
export function normalizeUid(input: string): string | null {
  const s = input.replace(/[\s-]/g, "").toUpperCase();
  if (s.length !== UID_LEN) return null;
  for (const ch of s) if (!ALPHABET.includes(ch)) return null;
  return s;
}

/** cyrb53：快、分布均匀，够做内容分发（不是加密用途） */
function cyrb53(str: string, seed = 0): number {
  let h1 = 0xdeadbeef ^ seed;
  let h2 = 0x41c6ce57 ^ seed;
  for (let i = 0; i < str.length; i++) {
    const ch = str.charCodeAt(i);
    h1 = Math.imul(h1 ^ ch, 2654435761);
    h2 = Math.imul(h2 ^ ch, 1597334677);
  }
  h1 = Math.imul(h1 ^ (h1 >>> 16), 2246822507) ^ Math.imul(h2 ^ (h2 >>> 13), 3266489909);
  h2 = Math.imul(h2 ^ (h2 >>> 16), 2246822507) ^ Math.imul(h1 ^ (h1 >>> 13), 3266489909);
  return 4294967296 * (2097151 & h2) + (h1 >>> 0);
}

/* ---------------- 分发 ---------------- */

/**
 * 从变体里稳定地选一个。
 *
 * salt 要语义化（"daily-quote-2026-12-05"），不要用纯随机——
 * 否则刷新一下就不一样，玩家立刻穿帮。
 */
export function pick(uid: string, salt: string, variants: readonly string[]): string {
  if (!variants.length) return "";
  const h = cyrb53(`${uid}|${salt}`);
  return variants[h % variants.length];
}

/** 同 pick，但返回索引（需要知道"这是第几个变体"时用） */
export function pickIndex(uid: string, salt: string, count: number): number {
  if (count <= 0) return 0;
  return cyrb53(`${uid}|${salt}`) % count;
}

/** 今天的日期串，用作 salt 的一部分 */
export function todayKey(d: Date = new Date()): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

/**
 * 按「天」分发：今天固定，明天会变。
 * 同一个 UID 在同一天永远得到同一个答案——这是「一人一世界」能成立的前提。
 */
export function dailyPick(uid: string, slot: string, variants: readonly string[], d?: Date): string {
  return pick(uid, `${slot}|${todayKey(d)}`, variants);
}

/**
 * 概率性分发：用来埋「只有少数人能看见」的线索。
 *
 * rate 是期望比例。比如 rate=0.02，大约 2% 的用户当天会命中。
 * 命中与否也由 UID 决定，所以刷新不会变。
 */
export function rarePick(
  uid: string,
  salt: string,
  variants: readonly string[],
  fallback: string,
  rate = 0.02
): string {
  if (!variants.length) return fallback;

  // 闸门和选择必须用两个独立的哈希：
  //   - 同一个哈希既判概率又选变体，会因为相关性让分布偏斜
  //   - 且不能用 h >>> 20 —— 位运算截断成 32 位，丢掉 cyrb53 的高位，实测命中率翻倍
  const gate = cyrb53(`${uid}|${salt}|gate`) % 10_000;
  if (gate >= Math.round(rate * 10_000)) return fallback;

  return variants[cyrb53(`${uid}|${salt}`) % variants.length];
}

/* ---------------- 本地存储 ---------------- */

function readRaw(): Identity | null {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const v = JSON.parse(raw) as Identity;
    return v && typeof v.uid === "string" && normalizeUid(v.uid) ? v : null;
  } catch {
    return null;
  }
}

function writeRaw(id: Identity): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(id));
  } catch {
    /* 隐私模式或配额满：当作没有身份，不影响功能 */
  }
}

/** 读身份；没有就生成一个（首次启动即为「你的世界」） */
export function ensureIdentity(): Identity {
  const existing = readRaw();
  if (existing) return existing;

  const id: Identity = { uid: newUid(), createdAt: Date.now() };
  writeRaw(id);
  return id;
}

/** 只读，不创建 */
export function getIdentity(): Identity | null {
  return readRaw();
}

/** 登录成功后写入服务端给的 UID（换设备也是同一个你） */
export function adoptIdentity(uid: string, email?: string, token?: string, name?: string): Identity {
  const norm = normalizeUid(uid);
  if (!norm) throw new Error("UID 格式不对");
  const prev = readRaw();
  const id: Identity = {
    uid: norm,
    createdAt: prev?.createdAt ?? Date.now(),
    name: name ?? prev?.name,
    email,
    token,
  };
  writeRaw(id);
  return id;
}

export function setDisplayName(name: string): Identity {
  const id = ensureIdentity();
  id.name = name.trim().slice(0, 24) || undefined;
  writeRaw(id);
  return id;
}

/** 退出登录：保留本地 UID（世界还是你的），只清掉账号信息 */
export function signOut(): Identity {
  const id = ensureIdentity();
  delete id.email;
  delete id.token;
  writeRaw(id);
  return id;
}

/* ---------------- 备份与恢复 ---------------- */

/**
 * 导出成一串可抄写的字符。
 * 用途：重装系统前抄下来，或者写进 ARG 的剧情里（"把你的身份抄下来，你可能会需要它"）。
 */
export function exportIdentity(id: Identity = ensureIdentity()): string {
  const payload = [id.uid, id.name ?? "", id.createdAt].join(".");
  // 简单校验位：不是防篡改，只是防止抄错
  const sum = [...payload].reduce((a, c) => (a + c.charCodeAt(0)) % 36, 0);
  return `${payload}.${sum.toString(36).toUpperCase()}`;
}

export function importIdentity(text: string): Identity | null {
  const parts = text.trim().split(".");
  if (parts.length !== 4) return null;
  const [rawUid, name, ts, check] = parts;
  const uid = normalizeUid(rawUid);
  if (!uid) return null;

  const payload = [uid, name, ts].join(".");
  const sum = [...payload].reduce((a, c) => (a + c.charCodeAt(0)) % 36, 0);
  if (sum.toString(36).toUpperCase() !== check.toUpperCase()) return null;

  const id: Identity = { uid, createdAt: Number(ts) || Date.now(), name: name || undefined };
  writeRaw(id);
  return id;
}
