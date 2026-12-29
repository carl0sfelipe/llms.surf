//! Streamer privacy: everything the browser can show passes through `mask`.
//! Home paths become `~`, and anything shaped like a credential is replaced.

const SECRET_PREFIXES: &[&str] = &[
    "sk-",
    "sk_",
    "ghp_",
    "gho_",
    "ghs_",
    "github_pat_",
    "xoxb-",
    "xoxp-",
    "AKIA",
    "AIza",
    "glpat-",
    "hf_",
    "pk_live_",
    "rk_live_",
];
const SECRET_KEYS: &[&str] = &[
    "token",
    "secret",
    "password",
    "passwd",
    "api_key",
    "apikey",
    "authorization",
    "bearer",
];

fn is_secret_char(c: char) -> bool {
    c.is_ascii_alphanumeric() || matches!(c, '-' | '_' | '.' | '/' | '+')
}

/// Replace credential-shaped words. A word is a run of `is_secret_char`.
fn mask_words(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut word = String::new();
    let mut prev_key = false;
    let flush = |word: &mut String, out: &mut String, prev_key: &mut bool| {
        if word.is_empty() {
            return;
        }
        let lower = word.to_ascii_lowercase();
        let prefixed = SECRET_PREFIXES
            .iter()
            .any(|p| word.starts_with(p) && word.len() >= p.len() + 12);
        let long_opaque = word.len() >= 40
            && word.chars().any(|c| c.is_ascii_digit())
            && word.chars().any(|c| c.is_ascii_alphabetic())
            && !word.contains('/');
        let after_key = *prev_key && word.len() >= 12;
        if prefixed || long_opaque || after_key {
            out.push_str("[masked]");
        } else {
            out.push_str(word);
        }
        *prev_key = SECRET_KEYS.iter().any(|k| lower.ends_with(k));
        word.clear();
    };
    for c in text.chars() {
        if is_secret_char(c) {
            word.push(c);
        } else {
            flush(&mut word, &mut out, &mut prev_key);
            if !matches!(c, ':' | '=' | ' ' | '"' | '\'') {
                prev_key = false;
            }
            out.push(c);
        }
    }
    flush(&mut word, &mut out, &mut prev_key);
    out
}

pub fn mask(text: &str, home: &str) -> String {
    let homed = if home.len() > 1 {
        text.replace(home, "~")
    } else {
        text.to_string()
    };
    mask_words(&homed)
}

pub fn home() -> String {
    std::env::var("HOME").unwrap_or_default()
}
