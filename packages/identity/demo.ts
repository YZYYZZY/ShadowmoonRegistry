/**
 * 身份系统演示
 *
 * 三件事一眼看清：
 *   1. 你的 UID 长什么样
 *   2. 今天你会看到哪句话
 *   3. 同样一天，49 个「别人」看到的是什么
 *
 * 最后一栏是重点：让「只有你看到这句」这件事变得可视。
 */

import { ensureIdentity, newUid, formatUid, exportIdentity, importIdentity, dailyPick, rarePick } from "./identity";
import { DAILY_VOICES, ANOMALIES } from "./voices";

const $ = (sel: string) => document.querySelector(sel) as HTMLElement;

let identity = ensureIdentity();

function voiceFor(uid: string, date = new Date()) {
  const normal = dailyPick(uid, "daily-quote", DAILY_VOICES, date);
  const anomaly = rarePick(uid, `anomaly|${date.toISOString().slice(0, 10)}`, ANOMALIES, "", 0.02);
  return {
    text: anomaly || normal,
    anomalous: !!anomaly,
    normal,
  };
}

function render() {
  const today = voiceFor(identity.uid);
  $("#uid").textContent = formatUid(identity.uid);
  $("#backup").textContent = exportIdentity(identity);
  $("#voice").textContent = today.text;
  $("#voice").classList.toggle("anomalous", today.anomalous);
  $("#flag").textContent = today.anomalous ? "（这条不是正常池里的）" : "";

  // 另外 49 个人
  const box = $("#others");
  box.innerHTML = "";
  let anomalCount = 0;
  for (let i = 0; i < 49; i++) {
    const other = newUid();
    const v = voiceFor(other);
    if (v.anomalous) anomalCount++;
    const row = document.createElement("div");
    row.className = "row" + (v.anomalous ? " hit" : "");
    row.innerHTML = `<span class="u mono">${formatUid(other)}</span><span class="t">${v.text}</span>`;
    box.append(row);
  }
  $("#hit-count").textContent = String(anomalCount);
}

$("#reroll").addEventListener("click", () => {
  localStorage.removeItem("shadowmoon.identity.v1");
  identity = ensureIdentity();
  render();
});

$("#restore").addEventListener("click", () => {
  const v = ($("#restore-input") as HTMLInputElement).value.trim();
  if (!v) return;
  const id = importIdentity(v);
  if (!id) {
    $("#restore-msg").textContent = "这串字符对不上，可能抄错了一位。";
    return;
  }
  identity = id;
  $("#restore-msg").textContent = "已恢复：" + formatUid(id.uid);
  render();
});

render();
