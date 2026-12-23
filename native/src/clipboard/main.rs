//! One short-lived process per explicit paste or copy-selection command.
//! Never persist data. The parent bounds the lifetime of blocked providers.
#[cfg(windows)]
mod memory;
#[cfg(windows)]
mod paste;
#[cfg(windows)]
mod selection;

#[cfg(windows)]
fn main() {
    use serde_json::json;
    use std::io::{self, Write};
    use windows_sys::Win32::System::Diagnostics::Debug::{
        SetErrorMode, SEM_FAILCRITICALERRORS, SEM_NOGPFAULTERRORBOX,
    };
    unsafe {
        SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX);
    }
    let (header, data) = match std::env::args().nth(1).as_deref() {
        Some("--version") => Ok((json!({"protocol":1}), Vec::new())),
        Some("--paste") => paste::read(),
        Some("--selection") => {
            selection::capture().map(|text| (json!({"ok":true,"text":text}), Vec::new()))
        }
        _ => Err("缺少剪贴板操作。"),
    }
    .unwrap_or_else(|error| (json!({"ok":false, "error":error}), Vec::new()));
    let mut output = io::stdout().lock();
    if writeln!(output, "{header}")
        .and_then(|_| output.write_all(&data))
        .is_err()
    {
        std::process::exit(1);
    }
}

#[cfg(not(windows))]
fn main() {}
