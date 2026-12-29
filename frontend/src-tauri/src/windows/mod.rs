//! Local-only, click-triggered Win32 capturable window enumerator & thumbnailer.
//!
//! Privacy & architecture boundaries:
//! - Runs strictly inside Tauri's native Rust core when invoked explicitly by the
//!   user opening the visual window picker or clicking Refresh.
//! - Never polled in the background, never exposed over FastAPI HTTP endpoints,
//!   and never transmitted to AI models or outer agent tools.
//! - Window thumbnails are captured purely in local memory via Win32
//!   `PrintWindow(PW_RENDERFULLCONTENT)` and encoded as small downscaled JPEGs
//!   for the desktop picker UI only (never written to disk).

pub mod enumeration;
pub mod thumbnail;

pub use enumeration::*;
pub use thumbnail::*;

#[cfg(test)]
mod tests;
