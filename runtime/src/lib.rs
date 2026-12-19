pub mod auth;
pub mod config;
pub mod control_api;
pub mod hardware;
pub mod http;
pub mod monitor;
pub mod router;
pub mod supervisor;

#[macro_export]
macro_rules! log {
    ($($arg:tt)*) => { eprintln!("[loki-runtime] {}", format!($($arg)*)) };
}
