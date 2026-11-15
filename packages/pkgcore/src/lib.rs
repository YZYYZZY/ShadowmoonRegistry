//! Shadowmoon 包管理内核：feed 解析、版本解析、依赖、sha256 校验、安装/卸载。

use std::cmp::Ordering;
use std::collections::BTreeMap;
use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct Feed {
    pub schema: u32,
    pub packages: BTreeMap<String, Package>,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct Package {
    pub name: String,
    #[serde(default)]
    pub summary: String,
    pub latest: String,
    pub versions: BTreeMap<String, VersionEntry>,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct VersionEntry {
    pub file: String,
    pub sha256: String,
    pub size: u64,
    pub entry: String,
    #[serde(default)]
    pub deps: BTreeMap<String, String>,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct Installed {
    pub id: String,
    pub version: String,
    pub entry: String,
    #[serde(default)]
    pub sha256: String,
}

pub fn install_root() -> PathBuf {
    let base = std::env::var("LOCALAPPDATA").unwrap_or_else(|_| ".".into());
    PathBuf::from(base).join("Shadowmoon").join("apps")
}

pub fn load_feed(dir: &Path) -> Result<Feed, String> {
    let path = dir.join("index.json");
    let text = fs::read_to_string(&path).map_err(|e| format!("read {} failed: {}", path.display(), e))?;
    serde_json::from_str(text.trim_start_matches('\u{feff}'))
        .map_err(|e| format!("parse feed failed: {}", e))
}

fn numbers(v: &str) -> Vec<u64> {
    v.split(|c: char| !c.is_ascii_digit())
        .filter(|s| !s.is_empty())
        .filter_map(|s| s.parse().ok())
        .collect()
}

pub fn cmp_version(a: &str, b: &str) -> Ordering {
    let pa = numbers(a);
    let pb = numbers(b);
    for i in 0..pa.len().max(pb.len()) {
        let x = *pa.get(i).unwrap_or(&0);
        let y = *pb.get(i).unwrap_or(&0);
        match x.cmp(&y) {
            Ordering::Equal => {}
            other => return other,
        }
    }
    Ordering::Equal
}

pub fn resolve<'a>(
    feed: &'a Feed,
    id: &str,
    version: Option<&str>,
) -> Result<(&'a VersionEntry, String), String> {
    let pkg = feed.packages.get(id).ok_or_else(|| format!("unknown package: {}", id))?;
    let ver = match version {
        Some(v) => {
            if !pkg.versions.contains_key(v) {
                return Err(format!("{} has no version {}", id, v));
            }
            v.to_string()
        }
        None => pkg.latest.clone(),
    };
    let entry = pkg
        .versions
        .get(&ver)
        .ok_or_else(|| format!("{} {} missing entry", id, ver))?;
    Ok((entry, ver))
}

fn pick_version(feed: &Feed, id: &str, req: &str) -> Option<String> {
    let pkg = feed.packages.get(id)?;
    let req = req.trim();

    let candidates: Vec<&String> = pkg.versions.keys().collect();
    let best = |filter: &dyn Fn(&str) -> bool| -> Option<String> {
        candidates
            .iter()
            .filter(|v| filter(v))
            .max_by(|a, b| cmp_version(a, b))
            .map(|v| (*v).clone())
    };

    if req.is_empty() || req == "*" {
        return Some(pkg.latest.clone());
    }
    if let Some(min) = req.strip_prefix(">=") {
        return best(&|v| cmp_version(v, min.trim()) != Ordering::Less);
    }
    if let Some(caret) = req.strip_prefix('^') {
        let major = numbers(caret).first().copied().unwrap_or(0);
        return best(&|v| numbers(v).first().copied().unwrap_or(0) == major);
    }
    if pkg.versions.contains_key(req) {
        return Some(req.to_string());
    }
    None
}

pub fn installed_version(id: &str) -> Option<String> {
    let text = fs::read_to_string(install_root().join(id).join("state.json")).ok()?;
    serde_json::from_str::<Installed>(text.trim_start_matches('\u{feff}'))
        .ok()
        .map(|r| r.version)
}

pub fn list_installed() -> Vec<Installed> {
    let mut out = Vec::new();
    if let Ok(rd) = fs::read_dir(install_root()) {
        for entry in rd.flatten() {
            if let Ok(text) = fs::read_to_string(entry.path().join("state.json")) {
                if let Ok(rec) = serde_json::from_str::<Installed>(text.trim_start_matches('\u{feff}')) {
                    out.push(rec);
                }
            }
        }
    }
    out.sort_by(|a, b| a.id.cmp(&b.id));
    out
}

pub fn sha256_file(path: &Path) -> Result<String, String> {
    let mut file = fs::File::open(path).map_err(|e| format!("open {}: {}", path.display(), e))?;
    let mut hasher = Sha256::new();
    let mut buf = [0u8; 65536];
    loop {
        let n = file.read(&mut buf).map_err(|e| e.to_string())?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
    }
    Ok(hasher.finalize().iter().map(|b| format!("{:02x}", b)).collect())
}

pub fn install(
    feed_dir: &Path,
    feed: &Feed,
    id: &str,
    version: Option<&str>,
) -> Result<Installed, String> {
    let (entry, ver) = resolve(feed, id, version)?;

    for (dep, req) in &entry.deps {
        if installed_version(dep).is_none() {
            let dep_ver =
                pick_version(feed, dep, req).ok_or_else(|| format!("cannot resolve {} {}", dep, req))?;
            install(feed_dir, feed, dep, Some(&dep_ver))?;
        }
    }

    let src = feed_dir.join(&entry.file);
    if !src.exists() {
        return Err(format!("package file missing: {}", src.display()));
    }

    let actual = sha256_file(&src)?;
    if !entry.sha256.is_empty() && actual != entry.sha256 {
        return Err(format!("sha256 mismatch for {}", id));
    }

    let dir = install_root().join(id);
    fs::create_dir_all(&dir).map_err(|e| e.to_string())?;

    let dest = dir.join(&entry.entry);
    fs::copy(&src, &dest).map_err(|e| format!("copy failed: {}", e))?;

    let rec = Installed {
        id: id.to_string(),
        version: ver,
        entry: entry.entry.clone(),
        sha256: actual,
    };
    let json = serde_json::to_string_pretty(&rec).map_err(|e| e.to_string())?;
    fs::write(dir.join("state.json"), json).map_err(|e| e.to_string())?;
    Ok(rec)
}

pub fn remove(id: &str) -> Result<(), String> {
    let dir = install_root().join(id);
    if dir.exists() {
        fs::remove_dir_all(&dir).map_err(|e| e.to_string())?;
    }
    Ok(())
}

pub fn check_updates(feed: &Feed) -> Vec<(String, String, String)> {
    let mut out = Vec::new();
    for rec in list_installed() {
        if let Some(pkg) = feed.packages.get(&rec.id) {
            if cmp_version(&pkg.latest, &rec.version) == Ordering::Greater {
                out.push((rec.id.clone(), rec.version.clone(), pkg.latest.clone()));
            }
        }
    }
    out
}
