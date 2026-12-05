/**
 * Shadowmoon 图标套系 → PNG / ICO
 *
 * 输入：svg/*.svg（96×96 viewBox，96×96 或 256×256 导出）
 * 输出：
 *   png/<id>_256.png             保留黑底（用于 ICO / 快捷方式）
 *   png/<id>_256_transparent.png 去掉第一行 rect 的透明版（用于界面内叠加）
 *   ico/<id>.ico                 16/32/48/256 四档
 *
 * 为什么保留两个版本：图标本体自带 #09090B 圆角底，
 * 而界面底色是 #050505——两者差一档，叠上去会看到一圈浅浅的方框。
 */

import { readdir, readFile, writeFile, mkdir } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { Resvg } from "@resvg/resvg-js";
import pngToIco from "png-to-ico";

const here = path.dirname(fileURLToPath(import.meta.url));
const svgDir = path.join(here, "svg");
const pngDir = path.join(here, "png");
const icoDir = path.join(here, "ico");

/** 01_Shadowmoon_Hub.svg → hub */
function toId(file) {
  return file
    .replace(/\.svg$/i, "")
    .replace(/^\d+_Shadowmoon_/i, "")
    .toLowerCase();
}

function render(svg, width) {
  const r = new Resvg(svg, { fitTo: { mode: "width", value: width }, background: "transparent" });
  return r.render().asPng();
}

/** 删掉自带的黑底 rect，得到透明版本 */
function stripBackground(svg) {
  return svg.replace(/<rect\s+width="96"\s+height="96"[^>]*\/>\s*/i, "");
}

async function main() {
  await mkdir(pngDir, { recursive: true });
  await mkdir(icoDir, { recursive: true });

  const files = (await readdir(svgDir)).filter((f) => f.toLowerCase().endsWith(".svg")).sort();
  if (!files.length) throw new Error("svg/ 里没有文件");

  for (const file of files) {
    const id = toId(file);
    const raw = await readFile(path.join(svgDir, file), "utf8");

    // 256 带底（ICO / 快捷方式用）
    await writeFile(path.join(pngDir, `${id}_256.png`), render(raw, 256));
    // 256 透明（界面内叠加用）
    await writeFile(path.join(pngDir, `${id}_256_transparent.png`), render(stripBackground(raw), 256));
    // 1024 带底：喂给 `tauri icon` 生成全套 (ico/icns/Square*Logo)
    await writeFile(path.join(pngDir, `${id}_1024.png`), render(raw, 1024));

    // ICO：Windows 会按需挑最合适的一档
    const sizes = [16, 32, 48, 256];
    const buffers = sizes.map((s) => render(raw, s));
    const ico = await pngToIco(buffers);
    await writeFile(path.join(icoDir, `${id}.ico`), ico);

    console.log(`${id.padEnd(11)} png×2 + ico(16/32/48/256)`);
  }
  console.log(`\n完成：${files.length} 个图标`);
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
