use crate::config::AppConfig;
use crate::engine::cookies::{cookies_to_header, TempCookieFile};
use crate::engine::router::{classify_url, RouteKind};
use crate::engine::{bunkr, bundle, direct, gallerydl, mega, sweep, yt_post, ytdlp, JobExtras, ProbeResult};
use crate::engines::EngineManager;

/// Probe any URL to inspect its items (for the Picker modal or pre-download inspection).
pub async fn probe_url(
    engines: &EngineManager,
    url: &str,
    playlist: bool,
    extras: Option<&JobExtras>,
    cfg: &AppConfig,
) -> Result<ProbeResult, String> {
    let trimmed = url.trim();
    if !trimmed.starts_with("http://") && !trimmed.starts_with("https://") {
        return Err("Invalid URL: must start with http:// or https://".to_string());
    }

    let decision = classify_url(trimmed, extras);
    let cookie_header = extras
        .and_then(|e| e.cookies.as_deref())
        .and_then(|c| cookies_to_header(c, trimmed));
    // Use ephemeral job_id=0-style unique timestamp for probe cookie file; dropped automatically on return.
    let probe_id = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_nanos() as u64)
        .unwrap_or(1);
    let temp_cookies = extras
        .and_then(|e| e.cookies.as_deref())
        .and_then(|c| TempCookieFile::create(probe_id, c));
    let cookie_path = temp_cookies.as_ref().map(|f| f.path());

    match decision.kind {
        RouteKind::Bundle => bundle::probe_bundle(trimmed, extras),
        RouteKind::BunkrAlbum | RouteKind::BunkrFile => {
            match bunkr::probe_bunkr(trimmed, extras, cookie_header.as_deref()).await {
                Ok(res) => Ok(res),
                Err(_) => gallerydl::probe_gallerydl(engines, trimmed, extras, cookie_path, cfg).await,
            }
        }
        RouteKind::MegaFolder | RouteKind::MegaFile => mega::probe_mega(trimmed).await,
        RouteKind::YoutubePost => {
            yt_post::probe_youtube_post(trimmed, extras, cookie_header.as_deref()).await
        }
        RouteKind::DirectImage | RouteKind::DirectFile => {
            let item = direct::probe_direct_url(trimmed, extras, cookie_header.as_deref()).await?;
            let title = item.title.clone();
            let thumb = item.thumb.clone();
            Ok(ProbeResult {
                url: trimmed.to_string(),
                route: decision.kind,
                title,
                author: None,
                thumb,
                is_collection: false,
                items: vec![item],
            })
        }
        RouteKind::Gallery => {
            match gallerydl::probe_gallerydl(engines, trimmed, extras, cookie_path, cfg).await {
                Ok(res) => Ok(res),
                Err(gdl_err) => {
                    // Fallback to yt-dlp if gallery-dl couldn't parse it
                    ytdlp::probe_ytdlp(engines, trimmed, playlist, extras, cookie_path, cfg)
                        .await
                        .map_err(|_| gdl_err)
                }
            }
        }
        RouteKind::Video => {
            match ytdlp::probe_ytdlp(engines, trimmed, playlist, extras, cookie_path, cfg).await {
                Ok(res) => Ok(res),
                Err(yt_err) => {
                    if ytdlp::is_unsupported_error(&yt_err) {
                        if let Ok(res) =
                            gallerydl::probe_gallerydl(engines, trimmed, extras, cookie_path, cfg)
                                .await
                        {
                            return Ok(res);
                        }
                        if let Ok(res) =
                            sweep::probe_sweep(trimmed, extras, cookie_header.as_deref()).await
                        {
                            return Ok(res);
                        }
                    }
                    Err(yt_err)
                }
            }
        }
        RouteKind::Fallback => sweep::probe_sweep(trimmed, extras, cookie_header.as_deref()).await,
    }
}
