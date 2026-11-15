// 生成 Shadowmoon 包 feed：把已构建的 exe 打包进 feed/files，算 sha256，写 index.json
import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";

const root = process.cwd();
const feedDir = path.join(root, "feed");
const filesDir = path.join(feedDir, "files");
fs.mkdirSync(filesDir, { recursive: true });

const registry = JSON.parse(fs.readFileSync(path.join(root, "registry", "apps.json"), "utf8"));
const packages = {};

for (const app of registry.apps) {
  const exeName = `shadowmoon-${app.id}.exe`;
  const exePath = path.join(root, "apps", app.id, "src-tauri", "target", "release", exeName);
  if (!fs.existsSync(exePath)) {
    console.log(`skip ${app.id}: 未构建`);
    continue;
  }

  const version = app.version;
  const fileName = `${app.id}-${version}.exe`;
  const dest = path.join(filesDir, fileName);
  fs.copyFileSync(exePath, dest);

  const buf = fs.readFileSync(exePath);
  const sha256 = crypto.createHash("sha256").update(buf).digest("hex");

  packages[app.id] = {
    name: app.name,
    summary: app.tagline,
    latest: version,
    versions: {
      [version]: {
        file: `files/${fileName}`,
        sha256,
        size: buf.length,
        entry: app.entry,
        deps: {},
      },
    },
  };
  console.log(`packed ${app.id} ${version} (${(buf.length / 1024 / 1024).toFixed(1)} MB)`);
}

const feed = {
  schema: 1,
  generatedAt: new Date().toISOString(),
  packages,
};

fs.writeFileSync(path.join(feedDir, "index.json"), JSON.stringify(feed, null, 2));
console.log(`feed written: ${Object.keys(packages).length} packages`);
