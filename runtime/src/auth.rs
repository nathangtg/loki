pub fn valid_token(value: &str) -> Option<String> {
    let value = value.strip_suffix('\n').unwrap_or(value);
    (value.len() == 64
        && value
            .bytes()
            .all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')))
    .then(|| value.to_string())
}

/// Resolves the local API credential exactly like the server: `LOKI_API_TOKEN`, then the login Keychain.
pub fn load_token() -> Option<String> {
    if let Ok(value) = std::env::var("LOKI_API_TOKEN") {
        return valid_token(&value);
    }
    keychain_token()
}

#[cfg(target_os = "macos")]
fn keychain_token() -> Option<String> {
    use std::io::Read;
    use std::process::{Command, Stdio};
    use std::time::{Duration, Instant};

    let mut child = Command::new("/usr/bin/security")
        .args([
            "find-generic-password",
            "-s",
            "com.loki.assistant.local-api",
            "-a",
            "orchestration",
            "-w",
        ])
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .ok()?;
    let deadline = Instant::now() + Duration::from_secs(10);
    loop {
        match child.try_wait().ok()? {
            Some(status) if status.success() => break,
            Some(_) => return None,
            None if Instant::now() >= deadline => {
                let _ = child.kill();
                let _ = child.wait();
                return None;
            }
            None => std::thread::sleep(Duration::from_millis(20)),
        }
    }
    let mut out = String::new();
    child.stdout.take()?.read_to_string(&mut out).ok()?;
    valid_token(&out)
}

#[cfg(not(target_os = "macos"))]
fn keychain_token() -> Option<String> {
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn accepts_only_64_lowercase_hex_characters() {
        let good = "ab12".repeat(16);
        assert_eq!(valid_token(&good), Some(good.clone()));
        assert_eq!(valid_token(&format!("{good}\n")), Some(good.clone()));
        assert_eq!(valid_token(&good.to_uppercase()), None);
        assert_eq!(valid_token("short"), None);
        assert_eq!(valid_token(&format!("{good}\r\n")), None);
    }
}
