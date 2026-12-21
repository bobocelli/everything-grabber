use crate::config;
use serde::{Deserialize, Serialize};
use std::fs;
use std::path::{Path, PathBuf};
use url::Url;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BrowserCookie {
    pub name: String,
    pub value: String,
    pub domain: String,
    #[serde(default = "default_path")]
    pub path: String,
    #[serde(default)]
    pub secure: bool,
    #[serde(default, alias = "httpOnly")]
    pub http_only: bool,
    #[serde(default, alias = "hostOnly")]
    pub host_only: bool,
    #[serde(default, alias = "expirationDate")]
    pub expiration_date: Option<f64>,
}

fn default_path() -> String {
    "/".to_string()
}

pub fn cookies_dir() -> PathBuf {
    config::app_data_dir().join("cookies")
}

/// Write browser cookies to a temporary Netscape `cookies.txt` file for one job.
/// Always deleted when the job finishes (via `TempCookieFile` Drop or `delete_cookie_file`).
pub fn write_netscape_cookie_file(
    job_id: u64,
    cookies: &[BrowserCookie],
) -> Result<PathBuf, String> {
    let dir = cookies_dir();
    fs::create_dir_all(&dir).map_err(|e| format!("Failed to create cookies dir: {e}"))?;

    let mut lines = vec!["# Netscape HTTP Cookie File".to_string(), String::new()];
    let mut written = 0usize;

    for c in cookies {
        let name = c.name.trim();
        let value = c.value.as_str();
        let mut domain = c.domain.trim().to_string();
        if name.is_empty()
            || domain.is_empty()
            || name.contains('\t')
            || name.contains('\n')
            || value.contains('\t')
            || value.contains('\n')
        {
            continue;
        }
        if c.host_only {
            domain = domain.trim_start_matches('.').to_string();
        } else if !domain.starts_with('.') {
            domain = format!(".{domain}");
        }
        let domain_field = if c.http_only {
            format!("#HttpOnly_{domain}")
        } else {
            domain
        };
        let include_subdomains = if c.host_only { "FALSE" } else { "TRUE" };
        let path = if c.path.is_empty() { "/" } else { c.path.as_str() };
        let secure = if c.secure { "TRUE" } else { "FALSE" };
        let expires = c
            .expiration_date
            .map(|e| e.max(0.0) as u64)
            .unwrap_or(0)
            .to_string();

        lines.push(format!(
            "{domain_field}\t{include_subdomains}\t{path}\t{secure}\t{expires}\t{name}\t{value}"
        ));
        written += 1;
    }

    if written == 0 {
        return Err("No valid cookies to write".to_string());
    }

    let path = dir.join(format!("job-{job_id}.txt"));
    fs::write(&path, lines.join("\n"))
        .map_err(|e| format!("Failed to write temporary cookie file: {e}"))?;

    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = fs::set_permissions(&path, fs::Permissions::from_mode(0o600));
    }

    Ok(path)
}

/// Format cookies matching `target_url` into a single `Cookie` HTTP header value.
pub fn cookies_to_header(cookies: &[BrowserCookie], target_url: &str) -> Option<String> {
    let host = Url::parse(target_url)
        .ok()
        .and_then(|u| u.host_str().map(|h| h.to_ascii_lowercase()))
        .unwrap_or_default();

    let mut pairs = Vec::new();
    for c in cookies {
        let name = c.name.trim();
        if name.is_empty() {
            continue;
        }
        if !host.is_empty() {
            let cd = c.domain.trim().trim_start_matches('.').to_ascii_lowercase();
            if !cd.is_empty() && host != cd && !host.ends_with(&format!(".{cd}")) {
                continue;
            }
        }
        pairs.push(format!("{name}={}", c.value));
    }
    if pairs.is_empty() {
        None
    } else {
        Some(pairs.join("; "))
    }
}

/// RAII guard that guarantees the temporary cookie file is deleted when dropped.
pub struct TempCookieFile {
    path: PathBuf,
}

impl TempCookieFile {
    pub fn create(job_id: u64, cookies: &[BrowserCookie]) -> Option<Self> {
        write_netscape_cookie_file(job_id, cookies)
            .ok()
            .map(|path| Self { path })
    }

    pub fn path(&self) -> &Path {
        &self.path
    }
}

impl Drop for TempCookieFile {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.path);
    }
}

/// Remove all leftover temporary cookie files (called on app startup & exit).
pub fn purge_all_cookie_files() {
    let dir = cookies_dir();
    if let Ok(entries) = fs::read_dir(&dir) {
        for entry in entries.flatten() {
            let _ = fs::remove_file(entry.path());
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn formats_cookie_header_filtered_by_domain() {
        let cookies = vec![
            BrowserCookie {
                name: "sid".into(),
                value: "abc".into(),
                domain: ".example.com".into(),
                path: "/".into(),
                secure: true,
                http_only: true,
                host_only: false,
                expiration_date: None,
            },
            BrowserCookie {
                name: "other".into(),
                value: "xyz".into(),
                domain: "unrelated.org".into(),
                path: "/".into(),
                secure: false,
                http_only: false,
                host_only: true,
                expiration_date: None,
            },
        ];
        let hdr = cookies_to_header(&cookies, "https://sub.example.com/page").unwrap();
        assert_eq!(hdr, "sid=abc");
    }
}
