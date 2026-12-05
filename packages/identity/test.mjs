// 纯 node 跑（Node 22+ 原生支持 TS 剥离类型）
import {
  newUid, formatUid, normalizeUid, pick, dailyPick, rarePick,
  exportIdentity, importIdentity,
} from "./identity.ts";

let pass = 0, fail = 0;
function ok(cond, label) {
  if (cond) { pass++; }
  else { fail++; console.log("  ✗ " + label); }
}

// 1. UID 格式
const u = newUid();
ok(/^[2-9A-HJKMNP-Z]{8}$/.test(u), `UID 格式 ${u}`);

// 2. 格式化往返
ok(normalizeUid(formatUid(u)) === u, "format/normalize 往返");

// 3. 非法输入
ok(normalizeUid("abc") === null, "拒绝过短");
ok(normalizeUid("00000000") === null, "拒绝含 0");
ok(normalizeUid("7K3M-9QX2") === "7K3M9QX2", "接受带连字符");

// 4. pick 稳定性（同一 uid+salt 永远同结果）
const variants = ["a","b","c","d","e","f","g","h"];
const r1 = pick(u, "slot-x", variants);
const r2 = pick(u, "slot-x", variants);
ok(r1 === r2, "pick 稳定");

// 5. salt 不同则可能不同（统计上应该分叉）
const s1 = new Set();
for (let i = 0; i < 200; i++) s1.add(pick(u, "slot-" + i, variants));
ok(s1.size > 3, `salt 影响结果（200 次覆盖 ${s1.size} 种）`);

// 6. 不同 uid 分布（1000 个 uid 应覆盖全部 8 种）
const dist = new Array(8).fill(0);
for (let i = 0; i < 1000; i++) {
  dist[variants.indexOf(pick(newUid(), "daily-quote", variants))]++;
}
ok(dist.every((n) => n > 60), `分布均匀 ${dist.join(",")}`);

// 7. dailyPick 按天变化
const d1 = dailyPick(u, "quote", variants, new Date("2026-12-05"));
const d1b = dailyPick(u, "quote", variants, new Date("2026-12-05"));
const d2 = dailyPick(u, "quote", variants, new Date("2026-12-06"));
ok(d1 === d1b, "同一天稳定");
ok(typeof d2 === "string", "跨天可计算");

// 8. rarePick 概率约 2%
let hits = 0;
for (let i = 0; i < 5000; i++) {
  const r = rarePick(newUid(), "anomaly|2026-12-05", ["X"], "normal", 0.02);
  if (r === "X") hits++;
}
const rate = hits / 5000;
ok(rate > 0.008 && rate < 0.035, `异常命中率 ${(rate*100).toFixed(1)}% (期望 2%)`);

// 9. 导出/导入往返
const exported = exportIdentity({ uid: u, name: "测试", createdAt: 1700000000000 });
const imported = importIdentity(exported);
ok(imported && imported.uid === u && imported.name === "测试", "导出/导入往返");

// 10. 校验位能抓出抄错
const broken = exported.slice(0, -1) + (exported.endsWith("A") ? "B" : "A");
ok(importIdentity(broken) === null, "校验位拒绝抄错");

console.log(`\n${pass} 通过 · ${fail} 失败`);
process.exit(fail ? 1 : 0);
