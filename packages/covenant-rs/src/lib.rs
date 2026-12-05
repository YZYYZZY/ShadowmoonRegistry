//! Shadowmoon 年度整活契约
//!
//! 一个文件、一条记录，15 个应用共用。
//!
//! 为什么放在 `%LOCALAPPDATA%\Shadowmoon\` 而不是各应用自己的目录：
//! 玩家在 Todo 里答应了，打开 Zip 不该再问一遍。身份是客户端级的，不是应用级的。
//!
//! 为什么要「用满 N 次才问」：
//! 第一次启动就弹窗，人会本能地点「暂不」。等到他真的用起来了，
//! 这个请求才有分量——这也是 ARG 想要的东西：他自己选的，不是被塞的。
//!
//! 为什么零依赖：
//! 只存 6 个字段，手写解析足够。引入 serde 会让 15 个应用的 Cargo.lock
//! 各自重新解析版本、连锁重编译（实测会撞上杀软拦新生成的 build script）。

use std::fs;
use std::io;
use std::path::PathBuf;

/// 用满几次才问
pub const ASK_AFTER_LAUNCHES: u32 = 3;

#[derive(Debug, Clone, PartialEq)]
pub struct Covenant {
    /// 结构版本，将来要迁移时用
    pub version: u32,
    /// 累计启动次数（所有应用共用）
    pub launches: u32,
    /// 首次启动时间（ISO8601，仅作展示，不参与判断）
    pub first_seen: String,
    /// 是否已接受
    pub answered: bool,
    /// 是否接受
    pub accepted: bool,
    /// 选了「不用再问」
    pub never_ask: bool,
    /// 作答时间
    pub answered_at: Option<String>,
}

impl Default for Covenant {
    fn default() -> Self {
        Self {
            version: 1,
            launches: 0,
            first_seen: now_iso(),
            answered: false,
            accepted: false,
            never_ask: false,
            answered_at: None,
        }
    }
}

impl Covenant {
    /// 该不该弹
    pub fn should_ask(&self) -> bool {
        !self.answered && !self.never_ask && self.launches >= ASK_AFTER_LAUNCHES
    }

    /// 还差几次才问
    pub fn launches_until_ask(&self) -> u32 {
        ASK_AFTER_LAUNCHES.saturating_sub(self.launches)
    }

    // ---------- 极简 JSON ----------
    // 只处理本结构需要的形态：扁平的 key: value，字符串带引号，其余当裸值。

    pub fn to_json(&self) -> String {
        let esc_first = json_escape(&self.first_seen);
        let answered_at = match &self.answered_at {
            Some(s) => format!("\"{}\"", json_escape(s)),
            None => "null".to_string(),
        };
        format!(
            "{{\n  \"version\": {},\n  \"launches\": {},\n  \"firstSeen\": \"{}\",\n  \"answered\": {},\n  \"accepted\": {},\n  \"neverAsk\": {},\n  \"answeredAt\": {}\n}}\n",
            self.version,
            self.launches,
            esc_first,
            self.answered,
            self.accepted,
            self.never_ask,
            answered_at
        )
    }

    pub fn from_json(s: &str) -> Self {
        let mut c = Covenant::default();
        for line in s.lines() {
            let line = line.trim().trim_end_matches(',');
            let Some((k, v)) = line.split_once(':') else { continue };
            let k = k.trim().trim_matches('"');
            let v = v.trim();
            let bare = v.trim_matches('"');
            match k {
                "version" => c.version = bare.parse().unwrap_or(1),
                "launches" => c.launches = bare.parse().unwrap_or(0),
                "firstSeen" => c.first_seen = bare.to_string(),
                "answered" => c.answered = bare == "true",
                "accepted" => c.accepted = bare == "true",
                "neverAsk" => c.never_ask = bare == "true",
                "answeredAt" => {
                    c.answered_at = if v == "null" || bare.is_empty() {
                        None
                    } else {
                        Some(bare.to_string())
                    }
                }
                _ => {}
            }
        }
        c
    }
}

fn json_escape(s: &str) -> String {
    s.replace('\\', "\\\\").replace('"', "\\\"")
}

/// 极简 ISO8601（UTC，够用且不引 chrono）
fn now_iso() -> String {
    let secs = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0);

    let days = secs.div_euclid(86_400);
    let rem = secs.rem_euclid(86_400);
    let (h, m, s) = (rem / 3600, (rem % 3600) / 60, rem % 60);
    let (y, mo, d) = civil_from_days(days);
    format!("{y:04}-{mo:02}-{d:02}T{h:02}:{m:02}:{s:02}Z")
}

/// Howard Hinnant 的 civil_from_days 算法
fn civil_from_days(z: i64) -> (i64, u32, u32) {
    let z = z + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = (z - era * 146_097) as u64;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe as i64 + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = (doy - (153 * mp + 2) / 5 + 1) as u32;
    let m = if mp < 10 { mp + 3 } else { mp - 9 } as u32;
    (if m <= 2 { y + 1 } else { y }, m, d)
}

/// 契约文件路径：`%LOCALAPPDATA%\Shadowmoon\covenant.json`
pub fn path() -> PathBuf {
    let base = std::env::var("LOCALAPPDATA")
        .map(PathBuf::from)
        .unwrap_or_else(|_| std::env::temp_dir());
    base.join("Shadowmoon").join("covenant.json")
}

pub fn load() -> Covenant {
    match fs::read_to_string(path()) {
        Ok(s) => Covenant::from_json(&s),
        Err(_) => Covenant::default(),
    }
}

pub fn save(c: &Covenant) -> io::Result<()> {
    let p = path();
    if let Some(dir) = p.parent() {
        fs::create_dir_all(dir)?;
    }
    // 先写临时文件再重命名，避免写一半断电留下坏 JSON
    let tmp = p.with_extension("json.tmp");
    fs::write(&tmp, c.to_json())?;
    fs::rename(&tmp, &p)
}

/// 每次应用启动调用一次
pub fn bump_launch() -> Covenant {
    let mut c = load();
    c.launches = c.launches.saturating_add(1);
    if c.first_seen.is_empty() {
        c.first_seen = now_iso();
    }
    let _ = save(&c);
    c
}

/// 作答。`never` 表示「不用再问」；`accepted=false && never=false` 表示暂不（下次还会问）
pub fn answer(accepted: bool, never: bool) -> Covenant {
    let mut c = load();
    c.accepted = accepted;
    c.answered = accepted; // 「暂不」不算作答，否则人就再也见不到这个请求了
    c.never_ask = never;
    c.answered_at = if accepted || never { Some(now_iso()) } else { None };
    let _ = save(&c);
    c
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn asks_only_after_enough_launches() {
        let mut c = Covenant::default();
        c.launches = 1;
        assert!(!c.should_ask());
        c.launches = ASK_AFTER_LAUNCHES;
        assert!(c.should_ask());
    }

    #[test]
    fn answered_or_never_stops_asking() {
        let mut c = Covenant::default();
        c.launches = 99;
        c.answered = true;
        assert!(!c.should_ask());

        let mut c2 = Covenant::default();
        c2.launches = 99;
        c2.never_ask = true;
        assert!(!c2.should_ask());
    }

    #[test]
    fn decline_keeps_asking_possible() {
        let mut c = Covenant::default();
        c.launches = 99;
        c.accepted = false;
        c.answered = false;
        c.never_ask = false;
        assert!(c.should_ask());
    }

    #[test]
    fn json_roundtrip() {
        let c = Covenant {
            launches: 7,
            answered: true,
            accepted: true,
            answered_at: Some("2026-12-05T09:00:00Z".into()),
            ..Covenant::default()
        };
        let s = c.to_json();
        let back = Covenant::from_json(&s);
        assert_eq!(back.launches, 7);
        assert!(back.accepted);
        assert_eq!(back.answered_at.as_deref(), Some("2026-12-05T09:00:00Z"));
    }

    #[test]
    fn json_null_answered_at() {
        let c = Covenant::default();
        let s = c.to_json();
        assert!(s.contains("\"answeredAt\": null"));
        assert_eq!(Covenant::from_json(&s).answered_at, None);
    }

    #[test]
    fn civil_date_matches_known_dates() {
        assert_eq!(civil_from_days(0), (1970, 1, 1));
        assert_eq!(civil_from_days(19_000), (2022, 1, 8));
    }
}
