use crate::config::ConfigStore;
use crate::engine::cookies::BrowserCookie;
use crate::engine::queue::QueueManager;
use crate::engine::router::will_likely_pick;
use crate::engine::{JobExtras, AVAILABLE_FORMATS};
use axum::extract::State;
use axum::http::{HeaderMap, HeaderName, HeaderValue, Method, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use rand::Rng;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::sync::atomic::{AtomicU16, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{SystemTime, UNIX_EPOCH};
use tokio::net::TcpListener;

pub const API_PORTS: [u16; 5] = [8787, 8788, 8789, 8790, 8791];

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ApiStatus {
    pub port: u16,
    pub pairing_left: u64,
    pub token_configured: bool,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ExtensionPickEvent {
    pub url: String,
    pub format: String,
    pub playlist: bool,
    pub extras: JobExtras,
}

pub struct ApiCallbacks {
    pub show_window: Arc<dyn Fn() + Send + Sync>,
    pub open_folder: Arc<dyn Fn(String) + Send + Sync>,
    pub on_paired: Arc<dyn Fn() + Send + Sync>,
    pub on_pick_request: Arc<dyn Fn(ExtensionPickEvent) + Send + Sync>,
}

pub struct ApiServerState {
    pub config_store: Arc<ConfigStore>,
    pub queue: Arc<QueueManager>,
    pub callbacks: ApiCallbacks,
    port: AtomicU16,
    pair_until: AtomicU64,
    token: Mutex<String>,
}

impl ApiServerState {
    pub fn new(
        config_store: Arc<ConfigStore>,
        queue: Arc<QueueManager>,
        callbacks: ApiCallbacks,
    ) -> Arc<Self> {
        let existing = config_store.get().token;
        let token = if existing.trim().len() >= 16 {
            existing
        } else {
            let fresh = generate_token();
            let _ = config_store.update(|c| c.token = fresh.clone());
            fresh
        };

        Arc::new(Self {
            config_store,
            queue,
            callbacks,
            port: AtomicU16::new(0),
            pair_until: AtomicU64::new(0),
            token: Mutex::new(token),
        })
    }

    pub fn port(&self) -> u16 {
        self.port.load(Ordering::Relaxed)
    }

    pub fn token(&self) -> String {
        self.token
            .lock()
            .map(|g| g.clone())
            .unwrap_or_default()
    }

    pub fn reset_token(&self) -> Result<String, String> {
        let fresh = generate_token();
        self.config_store.update(|c| c.token = fresh.clone())?;
        if let Ok(mut guard) = self.token.lock() {
            *guard = fresh.clone();
        }
        Ok(fresh)
    }

    pub fn open_pairing(&self, seconds: u64) -> u64 {
        let secs = seconds.clamp(10, 300);
        let until = now_unix_secs() + secs;
        self.pair_until.store(until, Ordering::Relaxed);
        secs
    }

    pub fn pairing_left(&self) -> u64 {
        let until = self.pair_until.load(Ordering::Relaxed);
        until.saturating_sub(now_unix_secs())
    }

    pub fn status(&self) -> ApiStatus {
        ApiStatus {
            port: self.port(),
            pairing_left: self.pairing_left(),
            token_configured: !self.token().is_empty(),
        }
    }
}

fn generate_token() -> String {
    let mut rng = rand::thread_rng();
    let mut bytes = [0u8; 16];
    rng.fill(&mut bytes);
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

fn now_unix_secs() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

fn origin_of(headers: &HeaderMap) -> &str {
    headers
        .get("origin")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("")
}

fn is_extension_origin(origin: &str) -> bool {
    origin.starts_with("chrome-extension://") || origin.starts_with("moz-extension://")
}

fn is_authed(headers: &HeaderMap, state: &ApiServerState) -> bool {
    let expected = state.token();
    if expected.is_empty() {
        return false;
    }
    let got = headers
        .get("x-omnigrab-token")
        .or_else(|| headers.get("x-ytgrab-token"))
        .and_then(|v| v.to_str().ok())
        .unwrap_or("");
    constant_time_eq(got.as_bytes(), expected.as_bytes())
}

fn constant_time_eq(a: &[u8], b: &[u8]) -> bool {
    if a.len() != b.len() {
        return false;
    }
    let mut diff = 0u8;
    for (&x, &y) in a.iter().zip(b.iter()) {
        diff |= x ^ y;
    }
    diff == 0
}

fn json_response(status: StatusCode, origin: &str, body: Value) -> Response {
    let mut resp = (status, Json(body)).into_response();
    let hdrs = resp.headers_mut();
    if is_extension_origin(origin) {
        if let Ok(val) = HeaderValue::from_str(origin) {
            hdrs.insert(HeaderName::from_static("access-control-allow-origin"), val);
        }
    } else if origin.is_empty() {
        hdrs.insert(
            HeaderName::from_static("access-control-allow-origin"),
            HeaderValue::from_static("*"),
        );
    }
    hdrs.insert(
        HeaderName::from_static("access-control-allow-headers"),
        HeaderValue::from_static("Content-Type, X-OmniGrab-Token, X-YTGrab-Token"),
    );
    hdrs.insert(
        HeaderName::from_static("access-control-allow-methods"),
        HeaderValue::from_static("GET, POST, OPTIONS"),
    );
    hdrs.insert(
        HeaderName::from_static("access-control-max-age"),
        HeaderValue::from_static("600"),
    );
    hdrs.insert(
        HeaderName::from_static("cache-control"),
        HeaderValue::from_static("no-store"),
    );
    resp
}

async fn handle_options(headers: HeaderMap) -> Response {
    json_response(StatusCode::OK, origin_of(&headers), json!({}))
}

async fn handle_ping(
    State(state): State<Arc<ApiServerState>>,
    headers: HeaderMap,
) -> Response {
    json_response(
        StatusCode::OK,
        origin_of(&headers),
        json!({
            "app": "ytgrab",
            "brand": "OmniGrab",
            "version": env!("CARGO_PKG_VERSION"),
            "ext_version": "5.1.3",
            "pairing": state.pairing_left() > 0,
        }),
    )
}

async fn handle_state(
    State(state): State<Arc<ApiServerState>>,
    headers: HeaderMap,
) -> Response {
    let origin = origin_of(&headers);
    if !is_authed(&headers, &state) {
        return json_response(StatusCode::UNAUTHORIZED, origin, json!({ "error": "not paired" }));
    }
    let cfg = state.config_store.get();
    let jobs = state.queue.extension_jobs_snapshot();
    json_response(
        StatusCode::OK,
        origin,
        json!({
            "folder": cfg.download_dir,
            "formats": AVAILABLE_FORMATS,
            "default_format": cfg.format,
            "look": cfg.theme,
            "language": cfg.language,
            "jobs": jobs,
        }),
    )
}

async fn handle_pair(
    State(state): State<Arc<ApiServerState>>,
    headers: HeaderMap,
) -> Response {
    let origin = origin_of(&headers);
    if !is_extension_origin(origin) {
        return json_response(StatusCode::FORBIDDEN, origin, json!({ "error": "forbidden" }));
    }
    if state.pairing_left() == 0 {
        return json_response(
            StatusCode::FORBIDDEN,
            origin,
            json!({ "error": "pairing is closed — click Pair in OmniGrab Settings first" }),
        );
    }
    (state.callbacks.on_paired)();
    json_response(StatusCode::OK, origin, json!({ "token": state.token() }))
}

#[derive(Debug, Deserialize)]
struct AddPayload {
    #[serde(default)]
    url: String,
    #[serde(default)]
    format: String,
    #[serde(default)]
    playlist: bool,
    #[serde(default)]
    cookies: Option<Vec<BrowserCookie>>,
    #[serde(default)]
    user_agent: Option<String>,
    #[serde(default)]
    referer: Option<String>,
    #[serde(default)]
    title: Option<String>,
    #[serde(default)]
    kind: Option<String>,
    #[serde(default)]
    items: Option<Vec<String>>,
    #[serde(default)]
    thumb: Option<String>,
}

async fn handle_add(
    State(state): State<Arc<ApiServerState>>,
    headers: HeaderMap,
    Json(payload): Json<AddPayload>,
) -> Response {
    let origin = origin_of(&headers);
    if !is_extension_origin(origin) {
        return json_response(StatusCode::FORBIDDEN, origin, json!({ "error": "forbidden" }));
    }
    if !is_authed(&headers, &state) {
        return json_response(StatusCode::UNAUTHORIZED, origin, json!({ "error": "not paired" }));
    }

    let url = payload.url.trim().to_string();
    if !url.starts_with("http://") && !url.starts_with("https://") {
        return json_response(StatusCode::BAD_REQUEST, origin, json!({ "error": "bad url" }));
    }

    let cookies = payload
        .cookies
        .map(|v| v.into_iter().take(500).collect::<Vec<_>>())
        .filter(|v| !v.is_empty());
    let has_login = cookies.is_some();

    let items = payload.items.map(|v| {
        v.into_iter()
            .filter(|u| (u.starts_with("http://") || u.starts_with("https://")) && u.len() < 4000)
            .take(3000)
            .collect::<Vec<_>>()
    });

    let kind = payload
        .kind
        .filter(|k| matches!(k.as_str(), "page" | "stream" | "embed" | "bundle"));

    let extras = JobExtras {
        cookies,
        user_agent: payload
            .user_agent
            .filter(|ua| ua.len() > 10 && ua.len() < 600),
        referer: payload
            .referer
            .filter(|r| r.starts_with("http"))
            .map(|r| r.chars().take(2000).collect()),
        title: payload
            .title
            .map(|t| t.trim().chars().take(300).collect::<String>())
            .filter(|t| !t.is_empty()),
        kind,
        items: items.filter(|v| !v.is_empty()),
        thumb: payload
            .thumb
            .filter(|t| t.starts_with("http") && t.len() < 2000),
        selected_items: None,
    };

    let cfg = state.config_store.get();
    let pick = will_likely_pick(&url, payload.playlist, cfg.pick_files, Some(&extras));

    if pick {
        (state.callbacks.show_window)();
        (state.callbacks.on_pick_request)(ExtensionPickEvent {
            url,
            format: payload.format,
            playlist: payload.playlist,
            extras,
        });
    } else if let Err(err) = state.queue.enqueue(
        url,
        (!payload.format.trim().is_empty()).then_some(payload.format),
        payload.playlist,
        Some(extras),
    ) {
        return json_response(StatusCode::BAD_REQUEST, origin, json!({ "error": err }));
    }

    json_response(
        StatusCode::OK,
        origin,
        json!({ "ok": true, "pick": pick, "login": has_login }),
    )
}

#[derive(Debug, Deserialize)]
struct CancelPayload {
    id: u64,
}

async fn handle_cancel(
    State(state): State<Arc<ApiServerState>>,
    headers: HeaderMap,
    Json(payload): Json<CancelPayload>,
) -> Response {
    let origin = origin_of(&headers);
    if !is_extension_origin(origin) {
        return json_response(StatusCode::FORBIDDEN, origin, json!({ "error": "forbidden" }));
    }
    if !is_authed(&headers, &state) {
        return json_response(StatusCode::UNAUTHORIZED, origin, json!({ "error": "not paired" }));
    }
    state.queue.cancel_job(payload.id);
    json_response(StatusCode::OK, origin, json!({ "ok": true }))
}

async fn handle_stop(
    State(state): State<Arc<ApiServerState>>,
    headers: HeaderMap,
) -> Response {
    let origin = origin_of(&headers);
    if !is_extension_origin(origin) {
        return json_response(StatusCode::FORBIDDEN, origin, json!({ "error": "forbidden" }));
    }
    if !is_authed(&headers, &state) {
        return json_response(StatusCode::UNAUTHORIZED, origin, json!({ "error": "not paired" }));
    }
    state.queue.stop_all();
    json_response(StatusCode::OK, origin, json!({ "ok": true }))
}

async fn handle_show(
    State(state): State<Arc<ApiServerState>>,
    headers: HeaderMap,
) -> Response {
    let origin = origin_of(&headers);
    if !is_extension_origin(origin) {
        return json_response(StatusCode::FORBIDDEN, origin, json!({ "error": "forbidden" }));
    }
    if !is_authed(&headers, &state) {
        return json_response(StatusCode::UNAUTHORIZED, origin, json!({ "error": "not paired" }));
    }
    (state.callbacks.show_window)();
    json_response(StatusCode::OK, origin, json!({ "ok": true }))
}

async fn handle_folder(
    State(state): State<Arc<ApiServerState>>,
    headers: HeaderMap,
) -> Response {
    let origin = origin_of(&headers);
    if !is_extension_origin(origin) {
        return json_response(StatusCode::FORBIDDEN, origin, json!({ "error": "forbidden" }));
    }
    if !is_authed(&headers, &state) {
        return json_response(StatusCode::UNAUTHORIZED, origin, json!({ "error": "not paired" }));
    }
    let dir = state.config_store.get().download_dir;
    (state.callbacks.open_folder)(dir);
    json_response(StatusCode::OK, origin, json!({ "ok": true }))
}

async fn handle_not_found(method: Method, headers: HeaderMap) -> Response {
    if method == Method::OPTIONS {
        return handle_options(headers).await;
    }
    json_response(
        StatusCode::NOT_FOUND,
        origin_of(&headers),
        json!({ "error": "no such endpoint" }),
    )
}

pub fn build_router(state: Arc<ApiServerState>) -> Router {
    Router::new()
        .route("/ping", get(handle_ping).options(handle_options))
        .route("/state", get(handle_state).options(handle_options))
        .route("/pair", post(handle_pair).options(handle_options))
        .route("/add", post(handle_add).options(handle_options))
        .route("/cancel", post(handle_cancel).options(handle_options))
        .route("/stop", post(handle_stop).options(handle_options))
        .route("/show", post(handle_show).options(handle_options))
        .route("/folder", post(handle_folder).options(handle_options))
        .fallback(handle_not_found)
        .with_state(state)
}

/// Bind to the first available port in `127.0.0.1:8787..=8791` and serve the local extension API.
pub fn spawn_api_server(state: Arc<ApiServerState>) {
    tauri::async_runtime::spawn(async move {
        let mut listener = None;
        for port in API_PORTS {
            match TcpListener::bind(("127.0.0.1", port)).await {
                Ok(l) => {
                    state.port.store(port, Ordering::Relaxed);
                    listener = Some(l);
                    break;
                }
                Err(_) => continue,
            }
        }
        let Some(listener) = listener else {
            return;
        };
        let app = build_router(state);
        let _ = axum::serve(listener, app).await;
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::engines::EngineManager;
    use crate::stats::StatsStore;
    use std::path::PathBuf;

    fn temp_dir(label: &str) -> PathBuf {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        std::env::temp_dir().join(format!("ytgrab-api-e2e-{label}-{nanos}"))
    }

    #[tokio::test]
    async fn e2e_extension_api_pairing_auth_and_queue_flow() {
        let dir = temp_dir("flow");
        std::fs::create_dir_all(&dir).unwrap();
        let cfg = Arc::new(ConfigStore::new(dir.join("config.json")));
        let stats = Arc::new(StatsStore::new(dir.join("stats.json")));
        let engines = Arc::new(EngineManager::new(dir.clone(), Arc::clone(&cfg)));
        let queue = QueueManager::new(dir.join("queue.json"), Arc::clone(&cfg), stats, engines);

        let paired_flag = Arc::new(std::sync::atomic::AtomicBool::new(false));
        let paired_clone = Arc::clone(&paired_flag);
        let state = ApiServerState::new(
            cfg,
            Arc::clone(&queue),
            ApiCallbacks {
                show_window: Arc::new(|| {}),
                open_folder: Arc::new(|_| {}),
                on_paired: Arc::new(move || paired_clone.store(true, Ordering::Relaxed)),
                on_pick_request: Arc::new(|_| {}),
            },
        );

        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let router = build_router(Arc::clone(&state));
        let server = tokio::spawn(async move {
            let _ = axum::serve(listener, router).await;
        });

        let base = format!("http://{addr}");
        let client = reqwest::Client::new();

        // 1. GET /ping works without auth
        let ping: Value = client
            .get(format!("{base}/ping"))
            .send()
            .await
            .unwrap()
            .json()
            .await
            .unwrap();
        assert_eq!(ping["app"], "ytgrab");
        assert_eq!(ping["pairing"], false);

        // 2. GET /state without token -> 401
        let unauth = client.get(format!("{base}/state")).send().await.unwrap();
        assert_eq!(unauth.status(), StatusCode::UNAUTHORIZED);

        // 3. POST /pair from web origin -> 403
        let bad_origin = client
            .post(format!("{base}/pair"))
            .header("Origin", "https://evil.example.com")
            .send()
            .await
            .unwrap();
        assert_eq!(bad_origin.status(), StatusCode::FORBIDDEN);

        // 4. POST /pair while closed -> 403
        let closed = client
            .post(format!("{base}/pair"))
            .header("Origin", "chrome-extension://testext")
            .send()
            .await
            .unwrap();
        assert_eq!(closed.status(), StatusCode::FORBIDDEN);

        // 5. Open 90s pairing window -> POST /pair succeeds & returns token
        state.open_pairing(90);
        let pair_resp: Value = client
            .post(format!("{base}/pair"))
            .header("Origin", "chrome-extension://testext")
            .send()
            .await
            .unwrap()
            .json()
            .await
            .unwrap();
        let token = pair_resp["token"].as_str().unwrap().to_string();
        assert!(token.len() >= 16);
        assert!(paired_flag.load(Ordering::Relaxed));

        // 6. POST /add enqueues a direct file job (pick=false)
        let add_resp: Value = client
            .post(format!("{base}/add"))
            .header("Origin", "chrome-extension://testext")
            .header("X-YTGrab-Token", &token)
            .json(&json!({
                "url": "https://cdn.example.com/image.png",
                "format": "Images · Original",
                "playlist": false,
                "title": "Sample Image"
            }))
            .send()
            .await
            .unwrap()
            .json()
            .await
            .unwrap();
        assert_eq!(add_resp["ok"], true);
        assert_eq!(add_resp["pick"], false);

        // 7. GET /state returns the queued job
        let st: Value = client
            .get(format!("{base}/state"))
            .header("X-YTGrab-Token", &token)
            .send()
            .await
            .unwrap()
            .json()
            .await
            .unwrap();
        assert_eq!(st["jobs"].as_array().unwrap().len(), 1);
        assert_eq!(st["jobs"][0]["title"], "Sample Image");
        assert_eq!(st["jobs"][0]["state"], "queued");

        // 8. POST /cancel cancels the job
        let job_id = st["jobs"][0]["id"].as_u64().unwrap();
        let cancel_resp = client
            .post(format!("{base}/cancel"))
            .header("Origin", "chrome-extension://testext")
            .header("X-YTGrab-Token", &token)
            .json(&json!({ "id": job_id }))
            .send()
            .await
            .unwrap();
        assert_eq!(cancel_resp.status(), StatusCode::OK);
        assert_eq!(queue.list_jobs()[0].state, crate::engine::queue::JobState::Cancelled);

        server.abort();
        let _ = std::fs::remove_dir_all(&dir);
    }
}
