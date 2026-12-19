use super::worker::{Kind, WorkerError, WorkerSpec};
use super::Router;
use crate::http;
use serde_json::{json, Value};
use std::io;
use std::os::unix::net::UnixStream;
use std::time::Duration;

const MAX_BODY_BYTES: usize = 16 << 20;
const CLIENT_IO_TIMEOUT: Duration = Duration::from_secs(30);

fn error(code: u16, kind: &str, message: &str) -> (u16, String) {
    (
        code,
        json!({"status": "error", "code": kind, "message": message}).to_string(),
    )
}

fn worker_error(err: WorkerError) -> (u16, String) {
    match err {
        WorkerError::Busy => error(
            409,
            "busy",
            "The worker is serving another model configuration",
        ),
        WorkerError::NoBinary => error(
            503,
            "llama_server_missing",
            "llama-server was not found; install llama.cpp or set LOKI_LLAMA_SERVER_PATH",
        ),
        WorkerError::StartFailed(message) => error(503, "worker_start_failed", &message),
    }
}

/// Adds the llama.cpp timings under stable names so Python does not depend on server internals.
pub fn add_telemetry(response: &mut Value) {
    let Some(timings) = response.get("timings") else {
        return;
    };
    let ms = |key: &str| timings.get(key).and_then(Value::as_f64).unwrap_or(0.0);
    let count = |key: &str| timings.get(key).and_then(Value::as_u64).unwrap_or(0);
    let telemetry = json!({
        "prompt_eval_ms": ms("prompt_ms"),
        "eval_ms": ms("predicted_ms"),
        "tokens_cached": count("cache_n"),
        "tokens_evaluated": count("prompt_n"),
    });
    response["telemetry"] = telemetry;
}

fn proxy(router: &Router, kind: Kind, path: &str, raw: &[u8]) -> (u16, String) {
    let Ok(Value::Object(mut body)) = serde_json::from_slice::<Value>(raw) else {
        return error(400, "invalid_json", "Request body must be a JSON object");
    };
    let spec = match body
        .remove("loki_worker")
        .map(serde_json::from_value::<WorkerSpec>)
    {
        Some(Ok(spec)) => spec,
        _ => {
            return error(
                400,
                "invalid_worker_spec",
                "loki_worker is missing or malformed",
            )
        }
    };
    if let Err(message) = spec.validate() {
        return error(400, "invalid_worker_spec", &message);
    }
    if kind == Kind::Llm {
        body.insert("stream".into(), Value::Bool(false));
        body.entry("cache_prompt").or_insert(Value::Bool(true));
    }

    let lease = match router.acquire(kind, &spec) {
        Ok(lease) => lease,
        Err(err) => return worker_error(err),
    };
    match lease.request("POST", path, &Value::Object(body).to_string()) {
        Ok((200, text)) => match serde_json::from_str::<Value>(&text) {
            Ok(mut parsed) => {
                if kind == Kind::Llm {
                    add_telemetry(&mut parsed);
                }
                (200, parsed.to_string())
            }
            Err(_) => error(
                502,
                "bad_worker_response",
                "The worker returned invalid JSON",
            ),
        },
        Ok((code, text)) => (code, text),
        Err(err) => error(
            502,
            "worker_unreachable",
            &format!("The worker did not answer: {err}"),
        ),
    }
}

fn evict(router: &Router, raw: &[u8]) -> (u16, String) {
    let kinds: Option<Vec<Kind>> = serde_json::from_slice::<Value>(raw)
        .ok()
        .and_then(|v| v.get("targets").and_then(Value::as_array).cloned())
        .filter(|targets| !targets.is_empty())
        .and_then(|targets| {
            targets
                .iter()
                .map(|t| t.as_str().and_then(Kind::from_name))
                .collect()
        });
    let Some(kinds) = kinds else {
        return error(
            400,
            "invalid_targets",
            "targets must list llm and/or embeddings",
        );
    };
    let results = router.evict(&kinds);
    let busy = results.values().any(|r| *r == "busy");
    (
        if busy { 409 } else { 200 },
        json!({"status": if busy { "busy" } else { "ok" }, "results": results}).to_string(),
    )
}

fn route(router: &Router, request: &http::Request) -> (u16, String) {
    match (request.method.as_str(), request.path.as_str()) {
        ("GET", "/health") => (200, json!({"status": "ok"}).to_string()),
        ("GET", "/v1/status") => (200, router.status().to_string()),
        ("POST", "/v1/chat/completions") => {
            proxy(router, Kind::Llm, "/v1/chat/completions", &request.body)
        }
        ("POST", "/v1/embeddings") => {
            proxy(router, Kind::Embeddings, "/v1/embeddings", &request.body)
        }
        ("POST", "/v1/evict") => evict(router, &request.body),
        _ => error(404, "not_found", "Not found"),
    }
}

pub fn handle(router: &Router, mut stream: UnixStream) -> io::Result<()> {
    stream.set_nonblocking(false)?;
    stream.set_read_timeout(Some(CLIENT_IO_TIMEOUT))?;
    stream.set_write_timeout(Some(CLIENT_IO_TIMEOUT))?;
    let (code, body) = match http::read_request(&mut stream, MAX_BODY_BYTES) {
        Ok(request) => route(router, &request),
        Err((code, message)) => error(code, "bad_request", message),
    };
    http::write_response(&mut stream, code, &body)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn telemetry_maps_llama_timings_to_stable_names() {
        let mut response = json!({
            "choices": [],
            "timings": {"prompt_ms": 12.5, "predicted_ms": 30.0, "cache_n": 7, "prompt_n": 3}
        });
        add_telemetry(&mut response);
        assert_eq!(
            response["telemetry"],
            json!({"prompt_eval_ms": 12.5, "eval_ms": 30.0, "tokens_cached": 7, "tokens_evaluated": 3})
        );
    }

    #[test]
    fn telemetry_is_omitted_without_timings() {
        let mut response = json!({"choices": []});
        add_telemetry(&mut response);
        assert!(response.get("telemetry").is_none());
    }
}
