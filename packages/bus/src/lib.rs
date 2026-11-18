/* Shadowmoon Bus · 本地协作总线
 *
 * 目标：让每个应用「单独能用、凑一起更强」。
 * - 任何应用都能当宿主（先抢到端口的就是），Hub 只是默认。
 * - 只监听 127.0.0.1，请求带 X-SM-Token。
 * - 没有宿主时，事件追加到 bus.jsonl，等下次有宿主再回放——发布方永远不会失败。
 */

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{
    collections::{HashMap, VecDeque},
    fs,
    io::{Read, Write},
    net::{TcpListener, TcpStream},
    path::PathBuf,
    sync::{Arc, Mutex},
    thread,
    time::{Duration, SystemTime, UNIX_EPOCH},
};

pub const PROTOCOL: u8 = 1;
const DEFAULT_PORTS: std::ops::RangeInclusive<u16> = 47800..=47820;
const PEER_TTL_MS: u64 = 20_000;
const MAX_EVENTS: usize = 500;
pub const MAX_LOG_LINES: usize = 200;

/* ================= 数据 ================= */

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Event {
    #[serde(default = "proto")]
    pub v: u8,
    pub id: u64,
    pub topic: String,
    pub from: String,
    pub ts: u64,
    #[serde(default)]
    pub data: Value,
}

fn proto() -> u8 {
    PROTOCOL
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Peer {
    pub id: String,
    pub name: String,
    #[serde(default)]
    pub caps: Vec<String>,
    /// 最后心跳（毫秒时间戳）
    pub seen: u64,
}

fn now_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}

/* ================= 路径 ================= */

/// 允许用 SHADOWMOON_BUS_DIR 覆盖（测试用）。
pub fn bus_dir() -> PathBuf {
    if let Ok(dir) = std::env::var("SHADOWMOON_BUS_DIR") {
        return PathBuf::from(dir);
    }
    let base = std::env::var("LOCALAPPDATA").unwrap_or_else(|_| ".".into());
    PathBuf::from(base).join("Shadowmoon")
}

pub fn port_path() -> PathBuf {
    bus_dir().join("bus.port")
}

pub fn token_path() -> PathBuf {
    bus_dir().join("bus.token")
}

pub fn log_path() -> PathBuf {
    bus_dir().join("bus.jsonl")
}

fn ensure_dir() {
    let _ = fs::create_dir_all(bus_dir());
}

/// 当前宿主的端口（读文件）。没有宿主返回 None。
pub fn host_port() -> Option<u16> {
    fs::read_to_string(port_path()).ok()?.trim().parse().ok()
}

pub fn host_token() -> Option<String> {
    let t = fs::read_to_string(token_path()).ok()?.trim().to_string();
    if t.is_empty() {
        None
    } else {
        Some(t)
    }
}

/* ================= 宿主 ================= */

struct State {
    events: VecDeque<Event>,
    next_id: u64,
    peers: HashMap<String, Peer>,
}

pub struct Host {
    port: u16,
    token: String,
    state: Arc<Mutex<State>>,
}

impl Host {
    /// 默认端口段启动；全部占用则返回错误（说明已有宿主，调用方应改用 Client）。
    pub fn start(app_id: &str, name: &str) -> Result<Host, String> {
        Host::start_in(app_id, name, DEFAULT_PORTS)
    }

    /// 指定端口段（测试用 0 表示由系统分配）。
    pub fn start_in(
        app_id: &str,
        name: &str,
        ports: std::ops::RangeInclusive<u16>,
    ) -> Result<Host, String> {
        ensure_dir();
        let mut listener = None;
        let mut bound = 0u16;
        for port in ports {
            if let Ok(l) = TcpListener::bind(("127.0.0.1", port)) {
                bound = l.local_addr().map(|a| a.port()).unwrap_or(port);
                listener = Some(l);
                break;
            }
        }
        let listener = listener.ok_or_else(|| "端口都被占用".to_string())?;
        let token = make_token();

        let state = Arc::new(Mutex::new(State {
            events: VecDeque::new(),
            next_id: 0,
            peers: HashMap::new(),
        }));

        // 回放上次遗留的事件，让「刚启动就能看到最近发生什么」
        if let Ok(text) = fs::read_to_string(log_path()) {
            if let Ok(mut st) = state.lock() {
                for line in text.lines().rev().take(MAX_LOG_LINES).collect::<Vec<_>>().into_iter().rev() {
                    if let Ok(ev) = serde_json::from_str::<Event>(line) {
                        st.next_id = st.next_id.max(ev.id);
                        st.events.push_back(ev);
                    }
                }
            }
        }

        let _ = fs::write(port_path(), bound.to_string());
        let _ = fs::write(token_path(), &token);

        // 宿主自己也登记为 peer
        if let Ok(mut st) = state.lock() {
            st.peers.insert(
                app_id.to_string(),
                Peer { id: app_id.to_string(), name: name.to_string(), caps: vec![], seen: now_ms() },
            );
        }

        let host_state = state.clone();
        let host_token = token.clone();
        thread::spawn(move || {
            for stream in listener.incoming() {
                let Ok(stream) = stream else { continue };
                let st = host_state.clone();
                let tk = host_token.clone();
                thread::spawn(move || handle(stream, st, &tk));
            }
        });

        // 心跳过期清理
        let sweep_state = state.clone();
        thread::spawn(move || loop {
            thread::sleep(Duration::from_secs(5));
            if let Ok(mut st) = sweep_state.lock() {
                let cutoff = now_ms().saturating_sub(PEER_TTL_MS);
                st.peers.retain(|_, p| p.seen >= cutoff);
            }
        });

        Ok(Host { port: bound, token, state })
    }

    pub fn port(&self) -> u16 {
        self.port
    }

    pub fn token(&self) -> &str {
        &self.token
    }

    pub fn peers(&self) -> Vec<Peer> {
        self.state
            .lock()
            .map(|st| st.peers.values().cloned().collect())
            .unwrap_or_default()
    }

    pub fn recent(&self, limit: usize) -> Vec<Event> {
        self.state
            .lock()
            .map(|st| st.events.iter().rev().take(limit).cloned().collect::<Vec<_>>().into_iter().rev().collect())
            .unwrap_or_default()
    }
}

fn make_token() -> String {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    format!("{:x}{:x}", nanos, std::process::id())
}

/* ================= HTTP 服务 ================= */

fn handle(mut stream: TcpStream, state: Arc<Mutex<State>>, token: &str) {
    let _ = stream.set_read_timeout(Some(Duration::from_secs(30)));
    let mut raw = Vec::new();
    let mut buf = [0u8; 4096];

    // 读到头部结束
    loop {
        match stream.read(&mut buf) {
            Ok(0) => return,
            Ok(n) => {
                raw.extend_from_slice(&buf[..n]);
                if raw.windows(4).any(|w| w == b"\r\n\r\n") {
                    break;
                }
                if raw.len() > 64 * 1024 {
                    return;
                }
            }
            Err(_) => return,
        }
    }

    let head_end = raw
        .windows(4)
        .position(|w| w == b"\r\n\r\n")
        .map(|i| i + 4)
        .unwrap_or(raw.len());
    let head = String::from_utf8_lossy(&raw[..head_end]).to_string();
    let mut lines = head.lines();
    let Some(request_line) = lines.next() else { return };
    let mut parts = request_line.split_whitespace();
    let method = parts.next().unwrap_or("GET").to_string();
    let target = parts.next().unwrap_or("/").to_string();

    let mut headers: HashMap<String, String> = HashMap::new();
    for line in lines {
        if let Some((k, v)) = line.split_once(':') {
            headers.insert(k.trim().to_ascii_lowercase(), v.trim().to_string());
        }
    }

    // 补读 body
    let want: usize = headers
        .get("content-length")
        .and_then(|v| v.parse().ok())
        .unwrap_or(0);
    let mut body = raw[head_end.min(raw.len())..].to_vec();
    while body.len() < want {
        match stream.read(&mut buf) {
            Ok(0) => break,
            Ok(n) => body.extend_from_slice(&buf[..n]),
            Err(_) => break,
        }
    }
    let body = String::from_utf8_lossy(&body).to_string();

    let (path, query) = match target.split_once('?') {
        Some((p, q)) => (p.to_string(), q.to_string()),
        None => (target.clone(), String::new()),
    };
    let param = |key: &str| -> Option<String> {
        query.split('&').find_map(|kv| {
            let (k, v) = kv.split_once('=')?;
            if k == key {
                Some(v.to_string())
            } else {
                None
            }
        })
    };

    if path == "/health" {
        return respond(&mut stream, 200, &json!({ "ok": true, "v": PROTOCOL, "ts": now_ms() }));
    }

    // 其余接口都要令牌
    if headers.get("x-sm-token").map(|s| s.as_str()) != Some(token) {
        return respond(&mut stream, 401, &json!({ "error": "bad token" }));
    }

    match (method.as_str(), path.as_str()) {
        ("POST", "/hello") => {
            let Ok(peer) = serde_json::from_str::<Peer>(&body) else {
                return respond(&mut stream, 400, &json!({ "error": "bad peer" }));
            };
            if let Ok(mut st) = state.lock() {
                st.peers.insert(
                    peer.id.clone(),
                    Peer { seen: now_ms(), ..peer },
                );
            }
            respond(&mut stream, 200, &json!({ "ok": true }))
        }
        ("GET", "/peers") => {
            let list = state
                .lock()
                .map(|st| st.peers.values().cloned().collect::<Vec<_>>())
                .unwrap_or_default();
            respond(&mut stream, 200, &json!({ "peers": list }))
        }
        ("POST", "/publish") => {
            #[derive(Deserialize)]
            struct Incoming {
                topic: String,
                from: String,
                #[serde(default)]
                data: Value,
            }
            let Ok(input) = serde_json::from_str::<Incoming>(&body) else {
                return respond(&mut stream, 400, &json!({ "error": "bad event" }));
            };
            if input.topic.trim().is_empty() {
                return respond(&mut stream, 400, &json!({ "error": "empty topic" }));
            }
            let ev = state.lock().map(|mut st| {
                st.next_id += 1;
                let ev = Event {
                    v: PROTOCOL,
                    id: st.next_id,
                    topic: input.topic,
                    from: input.from,
                    ts: now_ms(),
                    data: input.data,
                };
                st.events.push_back(ev.clone());
                while st.events.len() > MAX_EVENTS {
                    st.events.pop_front();
                }
                ev
            });
            match ev {
                Ok(ev) => {
                    append_log(&ev);
                    respond(&mut stream, 200, &json!({ "id": ev.id }))
                }
                Err(_) => respond(&mut stream, 500, &json!({ "error": "state" })),
            }
        }
        ("GET", "/poll") => {
            let since: u64 = param("since").and_then(|v| v.parse().ok()).unwrap_or(0);
            let wait: u64 = param("timeout")
                .and_then(|v| v.parse().ok())
                .unwrap_or(20_000)
                .min(20_000);
            let deadline = now_ms() + wait;
            loop {
                let batch: Vec<Event> = state
                    .lock()
                    .map(|st| st.events.iter().filter(|e| e.id > since).cloned().collect())
                    .unwrap_or_default();
                if !batch.is_empty() {
                    let next = batch.last().map(|e| e.id).unwrap_or(since);
                    return respond(&mut stream, 200, &json!({ "events": batch, "next": next }));
                }
                if now_ms() >= deadline {
                    return respond(&mut stream, 200, &json!({ "events": [], "next": since }));
                }
                thread::sleep(Duration::from_millis(120));
            }
        }
        _ => respond(&mut stream, 404, &json!({ "error": "not found" })),
    }
}

fn respond(stream: &mut TcpStream, status: u16, body: &Value) {
    let text = body.to_string();
    let reason = match status {
        200 => "OK",
        400 => "Bad Request",
        401 => "Unauthorized",
        404 => "Not Found",
        _ => "Error",
    };
    let head = format!(
        "HTTP/1.1 {status} {reason}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
        text.len()
    );
    let _ = stream.write_all(head.as_bytes());
    let _ = stream.write_all(text.as_bytes());
    let _ = stream.flush();
}

fn append_log(ev: &Event) {
    ensure_dir();
    if let Ok(line) = serde_json::to_string(ev) {
        if let Ok(mut f) = fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(log_path())
        {
            let _ = writeln!(f, "{line}");
        }
    }
}

/* ================= 客户端 ================= */

/// 应用侧客户端：宿主在就走 HTTP，不在就写日志兜底。
#[derive(Clone)]
pub struct Client {
    pub app: String,
    pub name: String,
    pub caps: Vec<String>,
}

impl Client {
    pub fn new(app: impl Into<String>, name: impl Into<String>, caps: &[&str]) -> Self {
        Self {
            app: app.into(),
            name: name.into(),
            caps: caps.iter().map(|s| s.to_string()).collect(),
        }
    }

    /// 探测当前宿主；没有则返回 None（应用应继续以「单机模式」运行）。
    pub fn probe() -> Option<(u16, String)> {
        let port = host_port()?;
        let body = http(port, "GET", "/health", None, None, 1200)?;
        if body.contains("\"ok\":true") {
            Some((port, host_token().unwrap_or_default()))
        } else {
            None
        }
    }

    pub fn hello(&self) -> bool {
        let Some((port, token)) = Client::probe() else { return false };
        let peer = Peer {
            id: self.app.clone(),
            name: self.name.clone(),
            caps: self.caps.clone(),
            seen: now_ms(),
        };
        let Ok(body) = serde_json::to_string(&peer) else { return false };
        http(port, "POST", "/hello", Some(&token), Some(&body), 2000).is_some()
    }

    /// 发布事件：宿主在就发，不在就进日志。返回事件 id（兜底时 None）。
    pub fn publish(&self, topic: &str, data: Value) -> Option<u64> {
        let payload = json!({ "topic": topic, "from": self.app, "data": data }).to_string();
        if let Some((port, token)) = Client::probe() {
            if let Some(resp) = http(port, "POST", "/publish", Some(&token), Some(&payload), 2000) {
                if let Some(body) = resp.split("\r\n\r\n").nth(1) {
                    if let Ok(v) = serde_json::from_str::<Value>(body) {
                        if let Some(id) = v.get("id").and_then(|x| x.as_u64()) {
                            return Some(id);
                        }
                    }
                }
            }
        }
        // 兜底：写日志，标一个自增 id 便于回看
        ensure_dir();
        let mut id = 0u64;
        if let Ok(text) = fs::read_to_string(log_path()) {
            id = text
                .lines()
                .filter_map(|l| serde_json::from_str::<Event>(l).ok())
                .map(|e| e.id)
                .max()
                .unwrap_or(0);
        }
        let ev = Event {
            v: PROTOCOL,
            id: id + 1,
            topic: topic.to_string(),
            from: self.app.clone(),
            ts: now_ms(),
            data,
        };
        append_log(&ev);
        None
    }

    /// 拉取 id > since 的事件；宿主不在时从日志里读。
    pub fn poll(&self, since: u64) -> (Vec<Event>, u64) {
        self.poll_with(since, 20_000)
    }

    /// 同上，但可指定长轮询等待时长（毫秒），便于测试与界面按需拉取。
    pub fn poll_with(&self, since: u64, wait_ms: u64) -> (Vec<Event>, u64) {
        if let Some((port, token)) = Client::probe() {
            let path = format!("/poll?since={since}&timeout={wait_ms}");
            if let Some(resp) = http(port, "GET", &path, Some(&token), None, wait_ms + 2000) {
                if let Some(body) = resp.split("\r\n\r\n").nth(1) {
                    if let Ok(v) = serde_json::from_str::<Value>(body) {
                        let events: Vec<Event> = serde_json::from_value(
                            v.get("events").cloned().unwrap_or(json!([])),
                        )
                        .unwrap_or_default();
                        let next = v.get("next").and_then(|x| x.as_u64()).unwrap_or(since);
                        return (events, next);
                    }
                }
            }
        }
        let events = recent_from_log(MAX_LOG_LINES)
            .into_iter()
            .filter(|e| e.id > since)
            .collect::<Vec<_>>();
        let next = events.last().map(|e| e.id).unwrap_or(since);
        (events, next)
    }

    pub fn peers(&self) -> Vec<Peer> {
        let Some((port, token)) = Client::probe() else { return Vec::new() };
        let Some(resp) = http(port, "GET", "/peers", Some(&token), None, 2000) else { return Vec::new() };
        let Some(body) = resp.split("\r\n\r\n").nth(1) else { return Vec::new() };
        serde_json::from_str::<Value>(body)
            .ok()
            .and_then(|v| serde_json::from_value(v.get("peers").cloned().unwrap_or(json!([]))).ok())
            .unwrap_or_default()
    }

    /// 命令：既不是发给某应用，也不是纯广播——它带着 `cmd`、可选 `args` 和回执地址
    /// `replyTo`，走同一套事件流。收到命令方用 `Client::reply()` 应答。
    ///
    /// 返回 `(request_id, event_id)`：`request_id` 由发起方分配、用于回执对齐，
    /// 传给 `await_reply(request_id, …)`；`event_id` 是事件流里的序号。
    pub fn send(&self, to: &str, cmd: &str, args: Value) -> Option<(u64, u64)> {
        let request_id = self.next_request_id();
        let data = json!({ "cmd": cmd, "args": args, "replyTo": self.app, "requestId": request_id });
        let id = self.publish(&format!("cmd.{to}"), data)?;
        Some((request_id, id))
    }

    /// 应答某条命令。`reply_to` 是对方在命令里给的回执地址（对方 app id），
    /// `request` 是发起方在命令 data 里给的 `requestId`，原样回传以对齐。
    pub fn reply(&self, reply_to: &str, request: u64, ok: bool, data: Value) -> Option<u64> {
        let payload = json!({ "replyTo": self.app, "request": request, "ok": ok, "data": data });
        self.publish(&format!("reply.{reply_to}"), payload)
    }

    /// 发起方等待 `request` 的回执。`wait_ms` 决定最长等多久（0 表示只检查已有事件）。
    /// 返回第一个匹配的回执 `(ok, data)`；等不到返回 None。
    /// 长轮询会阻塞，建议放在独立线程调用，避免卡住主线程。
    pub fn await_reply(&self, request: u64, wait_ms: u64) -> Option<(bool, Value)> {
        let topic = format!("reply.{}", self.app);
        let deadline = now_ms() + wait_ms;
        let mut since = 0u64;
        loop {
            let (events, next) = self.poll_with(since, 0);
            for ev in events {
                if ev.topic == topic {
                    if let Some(req) = ev.data.get("request").and_then(|v| v.as_u64()) {
                        if req == request {
                            let ok = ev.data.get("ok").and_then(|v| v.as_bool()).unwrap_or(false);
                            return Some((ok, ev.data.get("data").cloned().unwrap_or(json!(null))));
                        }
                    }
                }
            }
            since = next.max(since);
            if now_ms() >= deadline {
                return None;
            }
            thread::sleep(Duration::from_millis(100));
        }
    }

    /// 命令请求 id：进程内单调自增，足够本机区分并发命令。
    fn next_request_id(&self) -> u64 {
        use std::sync::atomic::{AtomicU64, Ordering};
        static COUNTER: AtomicU64 = AtomicU64::new(1);
        COUNTER.fetch_add(1, Ordering::Relaxed)
    }
}

/// 从未结束的日志里读最近 n 条（宿主启动时回放 / 无宿主时兜底）。
pub fn recent_from_log(limit: usize) -> Vec<Event> {
    let Ok(text) = fs::read_to_string(log_path()) else { return Vec::new() };
    let mut out: Vec<Event> = text
        .lines()
        .rev()
        .take(limit)
        .filter_map(|l| serde_json::from_str::<Event>(l).ok())
        .collect();
    out.reverse();
    out
}

fn http(port: u16, method: &str, path: &str, token: Option<&str>, body: Option<&str>, timeout_ms: u64) -> Option<String> {
    let mut stream = TcpStream::connect(("127.0.0.1", port)).ok()?;
    let _ = stream.set_read_timeout(Some(Duration::from_millis(timeout_ms)));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(timeout_ms)));

    let mut req = format!("{method} {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n");
    if let Some(t) = token {
        req.push_str(&format!("X-SM-Token: {t}\r\n"));
    }
    if let Some(b) = body {
        req.push_str(&format!("Content-Type: application/json\r\nContent-Length: {}\r\n", b.len()));
    }
    req.push_str("\r\n");
    stream.write_all(req.as_bytes()).ok()?;
    if let Some(b) = body {
        stream.write_all(b.as_bytes()).ok()?;
    }
    stream.flush().ok()?;

    let mut out = String::new();
    stream.read_to_string(&mut out).ok()?;
    if out.starts_with("HTTP/1.1 200") {
        Some(out)
    } else {
        None
    }
}

/* ================= 测试 ================= */

#[cfg(test)]
mod tests {
    use super::*;

    /// 测试串行锁：SHADOWMOON_BUS_DIR 是进程级环境变量，并行跑会互相踩。
    static LOCK: Mutex<()> = Mutex::new(());

    fn temp_dir(tag: &str) -> (std::sync::MutexGuard<'static, ()>, PathBuf) {
        let guard = LOCK.lock().unwrap_or_else(|e| e.into_inner());
        let dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join(".test-tmp")
            .join(format!("{tag}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        std::env::set_var("SHADOWMOON_BUS_DIR", &dir);
        (guard, dir)
    }

    #[test]
    fn host_serves_health_and_guards_token() {
        let (_g, _dir) = temp_dir("health");
        let host = Host::start_in("hub", "Hub", 0..=0).unwrap();
        let port = host.port();

        let ok = http(port, "GET", "/health", None, None, 1500).expect("health 应可用");
        assert!(ok.contains("\"ok\":true"));

        // 无令牌访问受保护接口应失败（http 只认 200）
        assert!(http(port, "GET", "/peers", None, None, 1500).is_none());
        assert!(http(port, "GET", "/peers", Some(host.token()), None, 1500).is_some());
    }

    #[test]
    fn hello_lists_peers() {
        let (_g, _dir) = temp_dir("peers");
        let host = Host::start_in("hub", "Hub", 0..=0).unwrap();
        // 让 Client 走 HTTP 而不是日志
        fs::write(port_path(), host.port().to_string()).unwrap();
        fs::write(token_path(), host.token()).unwrap();

        let drop = Client::new("drop", "Drop", &["transfer", "stream"]);
        let zip = Client::new("zip", "Zip", &["extract"]);
        assert!(drop.hello());
        assert!(zip.hello());

        let peers = host.peers();
        let ids: Vec<&str> = peers.iter().map(|p| p.id.as_str()).collect();
        assert!(ids.contains(&"drop"), "peers = {ids:?}");
        assert!(ids.contains(&"zip"));
        let caps = peers.iter().find(|p| p.id == "drop").unwrap().caps.clone();
        assert_eq!(caps, vec!["transfer".to_string(), "stream".to_string()]);
    }

    #[test]
    fn publish_then_poll() {
        let (_g, _dir) = temp_dir("publish");
        let host = Host::start_in("hub", "Hub", 0..=0).unwrap();
        fs::write(port_path(), host.port().to_string()).unwrap();
        fs::write(token_path(), host.token()).unwrap();

        let client = Client::new("drop", "Drop", &[]);
        let id = client.publish("drop.received", json!({ "files": 3 })).expect("应有事件 id");
        assert_eq!(id, 1);

        let (events, next) = client.poll(0);
        assert_eq!(events.len(), 1);
        assert_eq!(events[0].topic, "drop.received");
        assert_eq!(events[0].from, "drop");
        assert_eq!(events[0].data["files"], 3);
        assert_eq!(next, 1);

        // 再拉一次没有新事件
        let (empty, _) = client.poll_with(next, 250);
        assert!(empty.is_empty());
    }

    #[test]
    fn command_request_reply_roundtrip() {
        let (_g, _dir) = temp_dir("command");
        let host = Host::start_in("hub", "Hub", 0..=0).unwrap();
        fs::write(port_path(), host.port().to_string()).unwrap();
        fs::write(token_path(), host.token()).unwrap();

        let hub = Client::new("hub", "Hub", &[]);
        let drop = Client::new("drop", "Drop", &["transfer"]);

        // 在后台线程模拟 Drop 收到命令并应答
        let drop_bg = drop.clone();
        let handler = thread::spawn(move || {
            let (events, _) = drop_bg.poll(0);
            for ev in events {
                if ev.topic == "cmd.drop" {
                    let request = ev.data.get("requestId").and_then(|v| v.as_u64()).unwrap_or(0);
                    let reply_to = ev.data.get("replyTo").and_then(|v| v.as_str()).unwrap_or("hub");
                    drop_bg.reply(reply_to, request, true, json!({ "saved": 3 }));
                }
            }
        });

        // Hub 发起命令，返回 (request_id, event_id)
        let (request_id, _event_id) = hub
            .send("drop", "open", json!({ "dir": "C:/in" }))
            .expect("命令应发出");

        let _ = handler.join();

        // 等回执：topic = reply.hub，request = request_id
        let (ok, data) = hub.await_reply(request_id, 2000).expect("应收到回执");
        assert!(ok);
        assert_eq!(data["saved"], 3);
    }

    #[test]
    fn command_without_target_times_out() {
        let (_g, _dir) = temp_dir("command-timeout");
        let host = Host::start_in("hub", "Hub", 0..=0).unwrap();
        fs::write(port_path(), host.port().to_string()).unwrap();
        fs::write(token_path(), host.token()).unwrap();

        let hub = Client::new("hub", "Hub", &[]);
        // 无人应答，短等待后应返回 None（而不是死等或 panic）
        let result = hub.await_reply(99, 300);
        assert!(result.is_none());
    }

    #[test]
    fn falls_back_to_log_without_host() {
        let (_g, dir) = temp_dir("fallback");
        // 没有宿主：端口文件不存在
        let client = Client::new("zip", "Zip", &[]);
        assert!(Client::probe().is_none());
        assert!(client.publish("zip.done", json!({ "dir": "C:/out" })).is_none());

        let log = fs::read_to_string(log_path()).unwrap();
        assert!(log.contains("zip.done"), "事件应落进日志: {log}");

        let (events, _) = client.poll(0);
        assert_eq!(events.len(), 1);
        assert_eq!(events[0].topic, "zip.done");
        let _ = fs::remove_dir_all(&dir);
    }
}
