use crate::engine::direct::{download_batch, DirectItem};
use crate::engine::router::RouteKind;
use crate::engine::util::{
    build_http_client, extension_from_content_type, media_kind_from_ext, sanitize_filename,
};
use crate::engine::{DownloadOutcome, JobExtras, MediaKind, ProbeItem, ProbeResult, ProgressUpdate};
use regex::Regex;
use serde_json::Value;
use std::collections::BTreeMap;
use std::path::Path;
use std::sync::atomic::AtomicBool;
use std::sync::{Arc, OnceLock};

/// Extract the YouTube Community Post ID from `/post/{id}` or `/community?lb={id}`.
pub fn extract_post_id(url: &str) -> Option<String> {
    static RX: OnceLock<Regex> = OnceLock::new();
    let rx = RX.get_or_init(|| {
        Regex::new(
            r"(?i)^https?://(?:www\.|m\.)?youtube\.com/(?:post/(?P<id>Ug[\w-]+)|(?:channel/[^/]+|@[^/]+|c/[^/]+|user/[^/]+)/community\?(?:[^#]*&)?lb=(?P<lb>Ug[\w-]+))",
        )
        .unwrap()
    });
    let cap = rx.captures(url.trim())?;
    cap.name("id")
        .or_else(|| cap.name("lb"))
        .map(|m| m.as_str().to_string())
}

/// Probe a YouTube Community Post and return original uncropped `=s0` pictures (and attached videos).
pub async fn probe_youtube_post(
    url_str: &str,
    extras: Option<&JobExtras>,
    cookie_header: Option<&str>,
) -> Result<ProbeResult, String> {
    let post_id =
        extract_post_id(url_str).ok_or_else(|| "Not a YouTube Community Post URL".to_string())?;

    // Ensure EU consent bypass cookie `SOCS=CAI` is present when not already set
    let combined_cookie = match cookie_header {
        Some(existing) if existing.contains("SOCS=") => Some(existing.to_string()),
        Some(existing) => Some(format!("{existing}; SOCS=CAI")),
        None => Some("SOCS=CAI".to_string()),
    };

    let client = build_http_client(
        extras.and_then(|e| e.user_agent.as_deref()),
        Some("https://www.youtube.com/"),
        combined_cookie.as_deref(),
    )?;

    let page = client
        .get(format!("https://www.youtube.com/post/{post_id}"))
        .header("Accept-Language", "en-US,en;q=0.9")
        .send()
        .await
        .map_err(|e| format!("Failed fetching YouTube post: {e}"))?
        .text()
        .await
        .map_err(|e| format!("Failed reading YouTube post page: {e}"))?;

    let initial_data = extract_yt_initial_data(&page)
        .ok_or_else(|| "Could not find ytInitialData on YouTube post page".to_string())?;

    let post = find_first_key(&initial_data, "backstagePostRenderer").ok_or_else(|| {
        "That YouTube post is gone, or it's members-only".to_string()
    })?;

    let author = extract_runs(post.get("authorText"))
        .trim()
        .to_string();
    let author = if author.is_empty() {
        "YouTube".to_string()
    } else {
        author
    };
    let text = extract_runs(post.get("contentText"))
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ");

    let title = if !text.is_empty() {
        let short: String = text.chars().take(80).collect();
        format!("{author} — {short}")
    } else {
        format!("{author} post {post_id}")
    };

    let att = post.get("backstageAttachment");
    let mut pic_urls: Vec<String> = Vec::new();
    if let Some(att_val) = att {
        if let Some(images) = att_val
            .get("postMultiImageRenderer")
            .and_then(|m| m.get("images"))
            .and_then(|v| v.as_array())
        {
            for item in images {
                if let Some(u) = best_thumbnail_s0(item.get("backstageImageRenderer")) {
                    pic_urls.push(u);
                }
            }
        }
        if let Some(u) = best_thumbnail_s0(att_val.get("backstageImageRenderer")) {
            pic_urls.push(u);
        }
    }

    let mut items = Vec::new();
    for (i, pic_url) in pic_urls.into_iter().enumerate() {
        let ext = probe_image_ext(&client, &pic_url).await;
        let filename = sanitize_filename(
            &format!("{author}_{post_id}_{:02}.{ext}", i + 1),
            140,
        );
        items.push(ProbeItem {
            id: format!("{post_id}-img-{}", i + 1),
            title: filename,
            url: pic_url.clone(),
            thumb: Some(pic_url),
            kind: media_kind_from_ext(&ext),
            ext,
            size_bytes: None,
            duration_secs: None,
            width: None,
            height: None,
            source: "yt_post".to_string(),
            subpath: None,
            meta: BTreeMap::new(),
        });
    }

    // Collect attached video IDs if any
    if let Some(att_val) = att {
        let mut seen_vids = Vec::new();
        collect_string_key(att_val, "videoId", &mut seen_vids);
        seen_vids.sort();
        seen_vids.dedup();
        for vid in seen_vids {
            items.push(ProbeItem {
                id: vid.clone(),
                title: format!("{author} video ({vid}).mp4"),
                url: format!("https://www.youtube.com/watch?v={vid}"),
                thumb: Some(format!("https://i.ytimg.com/vi/{vid}/hqdefault.jpg")),
                ext: "mp4".to_string(),
                kind: MediaKind::Video,
                size_bytes: None,
                duration_secs: None,
                width: None,
                height: None,
                source: "yt_post_video".to_string(),
                subpath: None,
                meta: BTreeMap::new(),
            });
        }
    }

    if items.is_empty() {
        return Err("That YouTube post has no pictures or videos".to_string());
    }

    let thumb = items.first().and_then(|i| i.thumb.clone());
    Ok(ProbeResult {
        url: url_str.to_string(),
        route: RouteKind::YoutubePost,
        title,
        author: Some(author),
        thumb,
        is_collection: items.len() > 1,
        items,
    })
}

/// Download pictures from a YouTube Community Post directly via `direct::download_batch`.
#[allow(clippy::too_many_arguments)]
pub async fn download_youtube_post<F>(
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
        Some(sel) => (folder_title.unwrap_or("YouTube Post").to_string(), sel.to_vec()),
        None => {
            let probed = probe_youtube_post(url_str, extras, cookie_header.as_deref()).await?;
            (probed.title, probed.items)
        }
    };

    let direct_items: Vec<DirectItem> = items
        .iter()
        .filter(|i| i.source != "yt_post_video")
        .map(|i| DirectItem {
            url: i.url.clone(),
            filename: Some(i.title.clone()),
            subpath: None,
            referer: Some("https://www.youtube.com/".to_string()),
            size_bytes: i.size_bytes,
        })
        .collect();

    if direct_items.is_empty() {
        return Err("No downloadable images in YouTube post".to_string());
    }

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

fn best_thumbnail_s0(renderer: Option<&Value>) -> Option<String> {
    let thumbs = renderer?
        .get("image")?
        .get("thumbnails")?
        .as_array()?;
    let url = thumbs.last()?.get("url")?.as_str()?;
    let base = url.split('=').next().unwrap_or(url);
    Some(format!("{base}=s0"))
}

async fn probe_image_ext(client: &reqwest::Client, url: &str) -> String {
    if let Ok(resp) = client.head(url).send().await {
        if let Some(ct) = resp
            .headers()
            .get(reqwest::header::CONTENT_TYPE)
            .and_then(|v| v.to_str().ok())
        {
            if let Some(ext) = extension_from_content_type(ct) {
                return ext.to_string();
            }
        }
    }
    "jpg".to_string()
}

fn extract_yt_initial_data(page: &str) -> Option<Value> {
    let marker = page
        .find("var ytInitialData =")
        .map(|idx| idx + "var ytInitialData =".len())
        .or_else(|| {
            page.find("window[\"ytInitialData\"] =")
                .map(|idx| idx + "window[\"ytInitialData\"] =".len())
        })?;

    let slice = page[marker..].trim_start();
    if !slice.starts_with('{') {
        return None;
    }

    // Walk balanced braces respecting JSON string literals
    let bytes = slice.as_bytes();
    let mut depth = 0i32;
    let mut in_str = false;
    let mut escape = false;
    let mut end_idx = None;
    for (i, &b) in bytes.iter().enumerate() {
        if in_str {
            if escape {
                escape = false;
            } else if b == b'\\' {
                escape = true;
            } else if b == b'"' {
                in_str = false;
            }
            continue;
        }
        match b {
            b'"' => in_str = true,
            b'{' => depth += 1,
            b'}' => {
                depth -= 1;
                if depth == 0 {
                    end_idx = Some(i + 1);
                    break;
                }
            }
            _ => {}
        }
    }

    let json_slice = &slice[..end_idx?];
    serde_json::from_str::<Value>(json_slice).ok()
}

fn find_first_key<'a>(val: &'a Value, key: &str) -> Option<&'a Value> {
    match val {
        Value::Object(map) => {
            if let Some(found) = map.get(key) {
                return Some(found);
            }
            for v in map.values() {
                if let Some(found) = find_first_key(v, key) {
                    return Some(found);
                }
            }
            None
        }
        Value::Array(arr) => {
            for v in arr {
                if let Some(found) = find_first_key(v, key) {
                    return Some(found);
                }
            }
            None
        }
        _ => None,
    }
}

fn collect_string_key(val: &Value, key: &str, out: &mut Vec<String>) {
    match val {
        Value::Object(map) => {
            if let Some(s) = map.get(key).and_then(|v| v.as_str()) {
                out.push(s.to_string());
            }
            for v in map.values() {
                collect_string_key(v, key, out);
            }
        }
        Value::Array(arr) => {
            for v in arr {
                collect_string_key(v, key, out);
            }
        }
        _ => {}
    }
}

fn extract_runs(val: Option<&Value>) -> String {
    let Some(runs) = val.and_then(|v| v.get("runs")).and_then(|v| v.as_array()) else {
        return String::new();
    };
    let mut out = String::new();
    for r in runs {
        if let Some(t) = r.get("text").and_then(|v| v.as_str()) {
            out.push_str(t);
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn extracts_post_id_from_post_and_community_urls() {
        assert_eq!(
            extract_post_id("https://www.youtube.com/post/UgkxAbCd12345"),
            Some("UgkxAbCd12345".to_string())
        );
        assert_eq!(
            extract_post_id("https://www.youtube.com/@mkbhd/community?lb=Ugkx999888"),
            Some("Ugkx999888".to_string())
        );
        assert_eq!(
            extract_post_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
            None
        );
    }
}
