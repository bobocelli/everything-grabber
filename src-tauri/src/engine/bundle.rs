use crate::engine::direct::{download_batch, filename_from_url, DirectItem};
use crate::engine::router::RouteKind;
use crate::engine::util::{media_kind_from_ext, sanitize_filename, split_name};
use crate::engine::{DownloadOutcome, JobExtras, MediaKind, ProbeItem, ProbeResult, ProgressUpdate};
use std::collections::{BTreeMap, HashSet};
use std::path::Path;
use std::sync::atomic::AtomicBool;
use std::sync::Arc;

/// Convert an extension-scanned page bundle (SimpCity / XenForo / gallery page) into a `ProbeResult`.
pub fn probe_bundle(url_str: &str, extras: Option<&JobExtras>) -> Result<ProbeResult, String> {
    let raw_items = extras
        .and_then(|e| e.items.as_ref())
        .filter(|v| !v.is_empty())
        .ok_or_else(|| "Extension bundle contains no media items".to_string())?;

    let mut seen = HashSet::new();
    let mut items = Vec::new();
    for u in raw_items {
        let clean = u.trim();
        if !clean.starts_with("http://") && !clean.starts_with("https://") {
            continue;
        }
        if !seen.insert(clean.to_string()) {
            continue;
        }
        let fname = filename_from_url(clean);
        let ext = split_name(&fname, "jpg").1;
        let kind = media_kind_from_ext(&ext);
        let title = if fname == "download" {
            format!("item_{:03}.{}", items.len() + 1, ext)
        } else {
            sanitize_filename(&fname, 140)
        };
        items.push(ProbeItem {
            id: format!("bundle-{}", items.len() + 1),
            title,
            url: clean.to_string(),
            thumb: if matches!(kind, MediaKind::Image | MediaKind::Gif) {
                Some(clean.to_string())
            } else {
                None
            },
            ext,
            kind,
            size_bytes: None,
            duration_secs: None,
            width: None,
            height: None,
            source: "bundle".to_string(),
            subpath: None,
            meta: BTreeMap::new(),
        });
    }

    if items.is_empty() {
        return Err("No valid media URLs in extension bundle".to_string());
    }

    let title = extras
        .and_then(|e| e.title.clone())
        .filter(|s| !s.trim().is_empty())
        .unwrap_or_else(|| "Page Bundle".to_string());
    let thumb = items
        .first()
        .and_then(|i| i.thumb.clone())
        .or_else(|| extras.and_then(|e| e.thumb.clone()));

    Ok(ProbeResult {
        url: url_str.to_string(),
        route: RouteKind::Bundle,
        title,
        author: None,
        thumb,
        is_collection: items.len() > 1,
        items,
    })
}

/// Download all (or Picker-selected) items from an extension bundle using fast parallel Rust fetching.
#[allow(clippy::too_many_arguments)]
pub async fn download_bundle<F>(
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
        Some(sel) => (
            folder_title
                .or_else(|| extras.and_then(|e| e.title.as_deref()))
                .unwrap_or("Page Bundle")
                .to_string(),
            sel.to_vec(),
        ),
        None => {
            let probed = probe_bundle(url_str, extras)?;
            (probed.title, probed.items)
        }
    };

    let referer = extras
        .and_then(|e| e.referer.clone())
        .unwrap_or_else(|| url_str.to_string());

    let direct_items: Vec<DirectItem> = items
        .iter()
        .map(|i| DirectItem {
            url: i.url.clone(),
            filename: Some(i.title.clone()),
            subpath: i.subpath.clone(),
            referer: Some(referer.clone()),
            size_bytes: i.size_bytes,
        })
        .collect();

    download_batch(
        direct_items,
        base_dir,
        Some(&title),
        extras,
        cookie_header,
        concurrency.clamp(1, 6),
        clean_on_stop,
        cancel,
        on_progress,
    )
    .await
}
