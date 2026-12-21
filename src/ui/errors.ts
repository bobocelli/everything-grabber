import type { ResolvedLang } from "../types";

/**
 * Translates raw backend, network, curl, OS, or updater errors into clear,
 * plain-language bilingual messages (IT/EN) without raw technical codes.
 */
export function humanizeError(err: unknown, lang: ResolvedLang): string {
  const raw =
    err instanceof Error
      ? err.message
      : typeof err === "string"
        ? err
        : String(err ?? "");
  const trimmed = raw.trim();
  const isIt = lang === "it";

  if (!trimmed) {
    return isIt
      ? "Si è verificato un errore imprevisto. Riprova."
      : "An unexpected error occurred. Please try again.";
  }

  const low = trimmed.toLowerCase();

  if (
    low.includes("cancelled") ||
    low.includes("canceled") ||
    low.includes("annullat") ||
    low.includes("stopped by user")
  ) {
    return isIt ? "Operazione annullata." : "Operation cancelled.";
  }

  if (low.includes("already installing")) {
    return isIt
      ? "Questo motore è già in fase di installazione o aggiornamento."
      : "This engine is already being installed or updated.";
  }

  if (
    low.includes("cloudflare") ||
    low.includes("turnstile") ||
    low.includes("just a moment") ||
    low.includes("bot check")
  ) {
    return isIt
      ? "Il sito richiede una verifica anti-bot. Usa «Salva con Chrome» dall'estensione."
      : "This site requires a browser check. Use “Save with Chrome” from the extension.";
  }

  if (
    low.includes("mega") &&
    (low.includes("509") || low.includes("limit") || low.includes("-17") || low.includes("-4"))
  ) {
    return isIt
      ? "Limite gratuito di Mega raggiunto: attendi qualche ora e riprova (i file già salvati verranno saltati)."
      : "Mega's free download limit is reached — wait a few hours and retry (saved files are skipped).";
  }

  if (low.includes("bunkr") && low.includes("maintenance")) {
    return isIt
      ? "Il server di Bunkr è in manutenzione — riprova più tardi."
      : "Bunkr's file server is in maintenance — try again later.";
  }

  if (
    low.includes("exit code: 22") ||
    low.includes("exit status: 22") ||
    low.includes("unavailable on the server") ||
    low.includes("no matching release asset") ||
    low.includes("could not resolve latest tag")
  ) {
    return isIt
      ? "File di download non disponibile sul server remoto. Riprova tra qualche minuto o controlla se c'è un aggiornamento dell'app."
      : "The download file is currently unavailable on the remote server. Try again shortly or check for an app update.";
  }

  if (
    low.includes("exit code: 23") ||
    low.includes("access is denied") ||
    low.includes("permission denied") ||
    low.includes("os error 5") ||
    low.includes("os error 32") ||
    low.includes("being used by another process") ||
    low.includes("failed moving") ||
    low.includes("antivirus")
  ) {
    return isIt
      ? "Impossibile scrivere il file: controlla i permessi della cartella, chiudi eventuali download attivi o verifica che l'antivirus non stia bloccando l'eseguibile."
      : "Could not write the file: check folder permissions, stop active downloads, or verify your antivirus is not blocking the executable.";
  }

  if (
    low.includes("no space left") ||
    low.includes("disk full") ||
    low.includes("not enough space")
  ) {
    return isIt
      ? "Spazio su disco insufficiente nella cartella di destinazione."
      : "Not enough free disk space in the destination folder.";
  }

  if (
    low.includes("certificate") ||
    low.includes("schannel") ||
    low.includes("tls/ssl") ||
    low.includes("ssl") ||
    low.includes("exit code: 35") ||
    low.includes("exit code: 51") ||
    low.includes("exit code: 60")
  ) {
    return isIt
      ? "Connessione sicura (HTTPS/SSL) non riuscita: controlla data e ora del sistema, proxy o antivirus."
      : "Secure connection (HTTPS/SSL) failed: check your system clock, proxy, or antivirus.";
  }

  if (
    low.includes("invalid zip archive") ||
    low.includes("failed extracting") ||
    low.includes("failed to open zip")
  ) {
    return isIt
      ? "L'archivio scaricato sembra incompleto o danneggiato. Riprova il download."
      : "The downloaded archive appears incomplete or corrupted. Please try again.";
  }

  if (
    low.includes("429") ||
    low.includes("too many requests") ||
    low.includes("rate limit")
  ) {
    return isIt
      ? "Troppe richieste verso il server — attendi qualche minuto e riprova."
      : "Rate limited by the server — wait a few minutes and try again.";
  }

  if (
    low.includes("401") ||
    low.includes("403") ||
    low.includes("login required") ||
    low.includes("sign in to confirm") ||
    low.includes("members-only") ||
    low.includes("private video") ||
    low.includes("age-restricted")
  ) {
    return isIt
      ? "Accesso richiesto: invia il link dall'estensione con il login attivo per questo sito."
      : "Login required: send the link from the browser extension with site login enabled.";
  }

  if (
    low.includes("404") ||
    low.includes("not found") ||
    low.includes("video unavailable") ||
    low.includes("deleted")
  ) {
    return isIt
      ? "Contenuto non trovato o rimosso."
      : "Content not found or has been removed.";
  }

  if (
    low.includes("geo-restricted") ||
    low.includes("not available in your country")
  ) {
    return isIt
      ? "Questo contenuto non è disponibile nel tuo Paese."
      : "This content is not available in your country.";
  }

  if (low.includes("drm") || low.includes("widevine") || low.includes("fairplay")) {
    return isIt
      ? "Questo contenuto è protetto da DRM e non può essere scaricato."
      : "This content is DRM-protected and cannot be downloaded.";
  }

  if (low.includes("unsupported url") || low.includes("no video formats found")) {
    return isIt
      ? "Link non supportato o nessun media scaricabile trovato su questa pagina."
      : "Unsupported link or no downloadable media found on this page.";
  }

  if (low.includes("yt-dlp") && (low.includes("not installed") || low.includes("missing"))) {
    return isIt
      ? "Motore yt-dlp mancante: installalo dalle Impostazioni."
      : "yt-dlp engine is missing: install it in Settings.";
  }

  if (low.includes("gallery-dl") && (low.includes("not installed") || low.includes("missing"))) {
    return isIt
      ? "Motore gallery-dl mancante: installalo dalle Impostazioni."
      : "gallery-dl engine is missing: install it in Settings.";
  }

  if (low.includes("ffmpeg") && (low.includes("not installed") || low.includes("missing"))) {
    return isIt
      ? "FFmpeg mancante: installalo dalle Impostazioni per unire video/audio o convertire in MP3."
      : "FFmpeg is missing: install it in Settings to merge streams or convert to MP3.";
  }

  if (
    low.includes("dns") ||
    low.includes("timed out") ||
    low.includes("timeout") ||
    low.includes("connection refused") ||
    low.includes("connection reset") ||
    low.includes("failed to connect") ||
    low.includes("could not connect") ||
    low.includes("could not reach") ||
    low.includes("interrupted before finishing") ||
    low.includes("exit code: 6") ||
    low.includes("exit code: 7") ||
    low.includes("exit code: 18") ||
    low.includes("exit code: 28") ||
    low.includes("exit code: 56") ||
    low.includes("network")
  ) {
    return isIt
      ? "Errore di rete o connessione scaduta — controlla la connessione internet e riprova."
      : "Network error or connection timed out — check your internet connection and retry.";
  }

  if (
    low.includes("latest.json") ||
    low.includes("signature") ||
    low.includes("updater")
  ) {
    return isIt
      ? "Impossibile verificare gli aggiornamenti dell'app al momento. Riprova più tardi."
      : "Could not check for app updates right now. Please try again later.";
  }

  if (low.includes("curl is not available") || low.includes("curl not found")) {
    return isIt
      ? "Strumento di rete di sistema (curl) non trovato: imposta manualmente il percorso del motore."
      : "System download tool (curl) not found: set a custom engine path manually.";
  }

  // Fallback: clean technical prefixes and avoid leaking raw exit codes
  const firstLine = trimmed
    .split(/\r?\n/)
    .map((l) => l.trim())
    .find((l) => l.length > 0) ?? trimmed;
  const cleaned = firstLine
    .replace(/^(error|errore|invokeerror|tauri error)\s*:\s*/i, "")
    .replace(/\s*\(curl exit status:[^)]*\)/gi, "")
    .replace(/\s*\(os error \d+\)/gi, "")
    .trim();

  if (!cleaned) {
    return isIt
      ? "Si è verificato un errore durante l'operazione. Riprova."
      : "Something went wrong during the operation. Please try again.";
  }
  return cleaned.length > 220 ? `${cleaned.slice(0, 219)}…` : cleaned;
}
