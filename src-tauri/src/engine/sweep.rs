use crate::engine::direct::{download_batch, filename_from_url, DirectItem};
use crate::engine::router::RouteKind;
use crate::engine::util::{
    build_http_client, media_kind_from_ext, sanitize_filename, split_name, unescape_html,
};
use crate::engine::{DownloadOutcome, JobExtras, ProbeItem, ProbeResult, ProgressUpdate};
use regex::Regex;
use std::collections::{BTreeMap, HashSet};
use std::path::Path;
use std::sync::atomic::AtomicBool;
use std::sync::{Arc, OnceLock};
use url::Url;

/// Sweep an HTML page for embedded media streams (`.m3u8`, `.mpd`, `.mp4`, `.webm`, `.mp3`, etc.)
/// and "Download" button links, ranked by quality/relevance.
pub fn find_media_urls(html: &str, base_url: &str) -> Vec<String> {
    let mut text = html.to_string();
    for _ in 0..2 {
        text = unescape_html(&text)
            .replace("\\/", "/")
            .replace("\\u002F", "/")
            .replace("\\u002f", "/")
            .replace("\\u0026", "&")
            .replace("\\u003d", "=")
            .replace("\\u003D", "=");
    }

    static ABS_RX: OnceLock<Regex> = OnceLock::new();
    static REL_RX: OnceLock<Regex> = OnceLock::new();
    static SEG_RX: OnceLock<Regex> = OnceLock::new();

    let abs_rx = ABS_RX.get_or_init(|| {
        Regex::new(r#"https?://[^\s"'<>\\)]+\.(?:m3u8|mpd|mp4|m4v|webm|mov|mkv|mp3|m4a)(?:\?[^\s"'<>\\)]*)?"#)
            .unwrap()
    });
    let rel_rx = REL_RX.get_or_init(|| {
        Regex::new(r#"["']((?:/|\.\.?/)[^"'<>\\]+\.(?:m3u8|mpd|mp4|m4v|webm|mov|mkv|mp3|m4a)(?:\?[^"'<>\\]*)?)["']"#)
            .unwrap()
    });
    let seg_rx = SEG_RX.get_or_init(|| {
        Regex::new(r"(?i)(?:seg[-_]?\d+|chunk[-_]?\d+|part[-_]?\d+|frag[-_]?\d+|\.(?:ts|m4s))$")
            .unwrap()
    });

    let base = Url::parse(base_url).ok();
    let mut seen = HashSet::new();
    let mut found = Vec::new();

    let mut keep = |raw: &str| {
        let u = raw.trim_end_matches(|c| matches!(c, '.' | ',' | ';'));
        if !seen.insert(u.to_string()) {
            return;
        }
        let path = Url::parse(u)
            .map(|p| p.path().to_string())
            .unwrap_or_default();
        if seg_rx.is_match(&path)
            && !path.to_ascii_lowercase().ends_with(".m3u8")
            && !path.to_ascii_lowercase().ends_with(".mpd")
        {
            return;
        }
        found.push(u.to_string());
    };

    for m in abs_rx.find_iter(&text) {
        keep(m.as_str());
    }
    if let Some(ref base_u) = base {
        for cap in rel_rx.captures_iter(&text) {
            if let Some(rel) = cap.get(1) {
                if let Ok(joined) = base_u.join(rel.as_str()) {
                    keep(joined.as_str());
                }
            }
        }
    }

    found.sort_by_key(|u| -rank_media_url(u));
    found
}

fn rank_media_url(url: &str) -> i32 {
    let low = url.to_ascii_lowercase();
    let path = Url::parse(&low)
        .map(|p| p.path().to_string())
        .unwrap_or_else(|_| low.clone());
    let mut score = 0i32;
    if path.ends_with(".m3u8") || path.ends_with(".mpd") {
        score += 100;
    }
    if ["master", "playlist", "manifest", "index.m3u8"]
        .iter()
        .any(|k| path.contains(k))
    {
        score += 20;
    }
    for (q, pts) in [("2160", 14), ("1440", 12), ("1080", 10), ("720", 6), ("480", 3)] {
        if low.contains(q) {
            score += pts;
            break;
        }
    }
    if ["preview", "thumb", "sprite", "trailer", "teaser", "sample", "/ads/", "advert"]
        .iter()
        .any(|k| low.contains(k))
    {
        score -= 60;
    }
    if path.ends_with(".mp3") || path.ends_with(".m4a") {
        score -= 40;
    }
    score
}

/// Find explicit `<a download ... href="...">` or "Download" button links on simple file host pages.
pub fn find_download_links(html: &str, base_url: &str) -> Vec<String> {
    static A_RX: OnceLock<Regex> = OnceLock::new();
    let a_rx = A_RX.get_or_init(|| {
        Regex::new(r#"(?is)<a\b([^>]*?)href=["']([^"']+)["']([^>]*)>(.*?)</a>"#).unwrap()
    });
    let base = Url::parse(base_url).ok();
    let mut seen = HashSet::new();
    let mut out = Vec::new();

    for cap in a_rx.captures_iter(html) {
        let before = cap.get(1).map(|m| m.as_str()).unwrap_or("");
        let href = cap.get(2).map(|m| m.as_str()).unwrap_or("").trim();
        let after = cap.get(3).map(|m| m.as_str()).unwrap_or("");
        let label = cap.get(4).map(|m| m.as_str()).unwrap_or("").to_ascii_lowercase();
        let attrs = format!("{before} {after}").to_ascii_lowercase();

        let is_dl_btn = attrs.contains("download")
            || label.contains("download")
            || label.contains("scarica");
        if !is_dl_btn || href.is_empty() || href.starts_with('#') || href.starts_with("javascript:")
        {
            continue;
        }

        let resolved = if href.starts_with("http://") || href.starts_with("https://") {
            Some(href.to_string())
        } else {
            base.as_ref()
                .and_then(|b| b.join(href).ok())
                .map(|u| u.to_string())
        };
        if let Some(u) = resolved {
            if seen.insert(u.clone()) {
                out.push(u);
            }
        }
    }
    out
}

fn page_title_of(html: &str) -> String {
    static TITLE_RX: OnceLock<Regex> = OnceLock::new();
    let rx = TITLE_RX.get_or_init(|| Regex::new(r"(?is)<title[^>]*>(.*?)</title>").unwrap());
    rx.captures(html)
        .and_then(|c| c.get(1))
        .map(|m| {
            unescape_html(m.as_str())
                .split_whitespace()
                .collect::<Vec<_>>()
                .join(" ")
        })
        .unwrap_or_default()
}

/// Fetch an HTML page and extract candidate media streams or Download links for Picker/fallback.
pub async fn probe_sweep(
    url_str: &str,
    extras: Option<&JobExtras>,
    cookie_header: Option<&str>,
) -> Result<ProbeResult, String> {
    let client = build_http_client(
        extras.and_then(|e| e.user_agent.as_deref()),
        extras.and_then(|e| e.referer.as_deref()),
        cookie_header,
    )?;

    let html = client
        .get(url_str)
        .send()
        .await
        .map_err(|e| format!("Failed fetching page: {e}"))?
        .text()
        .await
        .map_err(|e| format!("Failed reading page body: {e}"))?;

    let title = {
        let t = page_title_of(&html);
        if t.is_empty() {
            extras
                .and_then(|e| e.title.clone())
                .unwrap_or_else(|| "Page Media".to_string())
        } else {
            t
        }
    };

    let mut urls = find_media_urls(&html, url_str);
    for dl in find_download_links(&html, url_str) {
        if !urls.contains(&dl) {
            urls.push(dl);
        }
    }

    if urls.is_empty() {
        return Err("No downloadable media found on this page".to_string());
    }

    let items: Vec<ProbeItem> = urls
        .into_iter()
        .take(50)
        .enumerate()
        .map(|(i, u)| {
            let fname = filename_from_url(&u);
            let ext = split_name(&fname, "mp4").1;
            ProbeItem {
                id: format!("sweep-{}", i + 1),
                title: sanitize_filename(&fname, 140),
                url: u,
                thumb: extras.and_then(|e| e.thumb.clone()),
                kind: media_kind_from_ext(&ext),
                ext,
                size_bytes: None,
                duration_secs: None,
                width: None,
                height: None,
                source: "sweep".to_string(),
                subpath: None,
                meta: BTreeMap::new(),
            }
        })
        .collect();

    Ok(ProbeResult {
        url: url_str.to_string(),
        route: RouteKind::Fallback,
        title,
        author: None,
        thumb: extras.and_then(|e| e.thumb.clone()),
        is_collection: items.len() > 1,
        items,
    })
}

/// Download the swept page items directly.
#[allow(clippy::too_many_arguments)]
pub async fn download_sweep<F>(
    url_str: &str,
    selected_items: Option<&[ProbeItem]>,
    base_dir: &Path,
    folder_title: Option<&str>,
    extras: Option<&JobExtras>,
    cookie_header: Option<String>,
    concurrency: usize,
    clean_on_stop: bool,
    cancel: Arc<AtomicBool>,
    on_progress: F,
) -> Result<DownloadOutcome, String>
where
    F: Fn(ProgressUpdate) + Send + Sync + 'static,
{
    let (title, items) = match selected_items.filter(|s| !s.is_empty()) {
        Some(sel) => (folder_title.unwrap_or("Page Media").to_string(), sel.to_vec()),
        None => {
            let probed = probe_sweep(url_str, extras, cookie_header.as_deref()).await?;
            (probed.title, probed.items.into_iter().take(1).collect())
        }
    };

    let direct_items: Vec<DirectItem> = items
        .iter()
        .map(|i| DirectItem {
            url: i.url.clone(),
            filename: Some(i.title.clone()),
            subpath: None,
            referer: Some(url_str.to_string()),
            size_bytes: i.size_bytes,
        })
        .collect();

    download_batch(
        direct_items,
        base_dir,
        Some(&title),
        extras,
        cookie_header,
        concurrency.min(4),
        clean_on_stop,
        cancel,
        on_progress,
    )
    .await
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sweeps_and_ranks_media_and_download_links() {
        let html = r#"
            <html><head><title>Demo Page</title></head>
            <body>
                <script>
                    var a = "https:\/\/cdn.example.com\/preview_thumb.mp4";
                    var b = "https:\/\/cdn.example.com\/video_1080\/master.m3u8?token=1";
                    var c = "https:\/\/cdn.example.com\/seg_001.ts";
                </script>
                <a href="/files/archive.zip" download>Download ZIP</a>
            </body></html>
        "#;
        let media = find_media_urls(html, "https://example.com/watch");
        assert_eq!(media[0], "https://cdn.example.com/video_1080/master.m3u8?token=1");
        assert!(!media.iter().any(|u| u.ends_with(".ts")));

        let dls = find_download_links(html, "https://example.com/watch");
        assert_eq!(dls, vec!["https://example.com/files/archive.zip"]);
    }
}
