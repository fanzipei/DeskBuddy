use crate::memory::*;
use std::{
    mem::size_of,
    ptr::null_mut,
    thread::sleep,
    time::{Duration, Instant},
};
use windows_sys::{
    core::w,
    Win32::{
        Foundation::*,
        System::DataExchange::*,
        UI::{Input::KeyboardAndMouse::*, WindowsAndMessaging::*},
    },
};

struct Owner(HWND);
impl Drop for Owner {
    fn drop(&mut self) {
        unsafe {
            DestroyWindow(self.0);
        }
    }
}

fn supported(format: u32) -> bool {
    if matches!(format, 1 | 7 | DIB | TEXT | FILES | 16 | DIB_V5) {
        return true;
    }
    if format < 0xc000 {
        return false;
    }
    let mut name = [0u16; 256];
    let len = unsafe { GetClipboardFormatNameW(format, name.as_mut_ptr(), name.len() as i32) };
    len > 0
        && matches!(
            String::from_utf16_lossy(&name[..len as usize])
                .to_ascii_lowercase()
                .as_str(),
            "html format"
                | "rich text format"
                | "rich text format without objects"
                | "png"
                | "image/png"
                | "text/html"
                | "text/plain"
                | "text/uri-list"
                | "utf8_string"
                | "csv"
                | "text/csv"
                | "uniformresourcelocator"
                | "uniformresourcelocatorw"
                | "filename"
                | "filenamew"
                | "preferred dropeffect"
        )
}

fn sequence() -> u32 {
    unsafe { GetClipboardSequenceNumber() }
}

fn snapshot() -> Result<(Vec<Replacement>, u32)> {
    let clipboard = Clipboard::open(null_mut())?;
    let mut remaining = MAX_BYTES;
    let mut saved = Vec::new();
    let mut format = 0;
    loop {
        unsafe {
            SetLastError(0);
            format = EnumClipboardFormats(format);
            if format == 0 {
                if GetLastError() != 0 {
                    return Err("无法读取原剪贴板。");
                }
                break;
            }
        }
        if supported(format) {
            if let Some(bytes) = clipboard.read(format, remaining)? {
                remaining -= bytes.len();
                // Preallocate before sending Ctrl+C so allocation failures do not
                // disturb the existing clipboard.
                saved.push(Replacement::new(format, &bytes)?);
            }
        }
    }
    Ok((saved, sequence()))
}

fn restore(saved: Vec<Replacement>, expected: u32) -> Result<()> {
    if saved.is_empty() {
        return Ok(());
    }
    let owner = unsafe {
        CreateWindowExW(
            0,
            w!("STATIC"),
            w!("DeskBuddy clipboard"),
            0,
            0,
            0,
            0,
            0,
            HWND_MESSAGE,
            null_mut(),
            null_mut(),
            std::ptr::null(),
        )
    };
    if owner.is_null() {
        return Err("无法恢复剪贴板。");
    }
    let owner = Owner(owner);
    let guard = Clipboard::open(owner.0)?;
    restore_if_unchanged(expected, sequence(), || {
        if unsafe { EmptyClipboard() } == 0 {
            return Err("无法恢复剪贴板。");
        }
        for item in saved {
            item.publish(&guard)?;
        }
        Ok(())
    })
}

fn restore_if_unchanged(
    expected: u32,
    current: u32,
    write: impl FnOnce() -> Result<()>,
) -> Result<()> {
    if expected == current {
        write()?;
    }
    Ok(())
}

fn copy_chord() -> [INPUT; 4] {
    [
        (VK_CONTROL, 0),
        (VK_C, 0),
        (VK_C, KEYEVENTF_KEYUP),
        (VK_CONTROL, KEYEVENTF_KEYUP),
    ]
    .map(|(key, flags)| INPUT {
        r#type: INPUT_KEYBOARD,
        Anonymous: INPUT_0 {
            ki: KEYBDINPUT {
                wVk: key,
                dwFlags: flags,
                ..Default::default()
            },
        },
    })
}

fn verify_target(same_window: bool, previous: u32, current: u32) -> Result<()> {
    if !same_window {
        return Err("当前窗口已切换，请重新选中文字。");
    }
    if previous != current {
        return Err("剪贴板已变化，请重新选中文字。");
    }
    Ok(())
}

pub fn capture() -> Result<String> {
    let foreground = unsafe { GetForegroundWindow() };
    let end = Instant::now() + Duration::from_millis(1500);
    while [VK_CONTROL, VK_MENU, VK_SHIFT, VK_LWIN, VK_RWIN]
        .iter()
        .any(|&key| unsafe { GetAsyncKeyState(key as i32) < 0 })
    {
        if Instant::now() >= end {
            return Err("请松开快捷键后重试。");
        }
        sleep(Duration::from_millis(15));
    }
    let (saved, previous) = snapshot()?;
    verify_target(
        !foreground.is_null() && foreground == unsafe { GetForegroundWindow() },
        previous,
        sequence(),
    )?;
    let chord = copy_chord();
    if unsafe { SendInput(4, chord.as_ptr(), size_of::<INPUT>() as i32) } != 4 {
        return Err("无法向当前窗口发送按键，请使用普通权限窗口后重试。");
    }
    let end = Instant::now() + Duration::from_millis(1200);
    while Instant::now() < end {
        let copied = sequence();
        if copied != previous {
            let clipboard = Clipboard::open(null_mut())?;
            if sequence() != copied {
                return Err("剪贴板已变化，请重新选中文字。");
            }
            let text = clipboard.text();
            let after_render = sequence();
            drop(clipboard);
            // A new user copy takes priority. A failed restoration must not
            // turn a successfully captured selection into a failed request.
            let _ = restore(saved, after_render);
            let text = text?;
            if text.trim().is_empty() {
                return Err("选中内容不是文字，请使用截图识别。");
            }
            return Ok(text);
        }
        sleep(Duration::from_millis(30));
    }
    Err("没有读取到选中文字，请重新选中后重试。")
}

#[test]
fn only_restore_the_copy_we_observed() {
    restore_if_unchanged(12, 99, || panic!("newer data overwritten")).unwrap();
    let mut writes = 0;
    restore_if_unchanged(12, 12, || {
        writes += 1;
        Ok(())
    })
    .unwrap();
    assert_eq!(writes, 1);
    assert!(verify_target(false, 12, 12).is_err());
    assert!(verify_target(true, 12, 13).is_err());
    assert!(verify_target(true, 12, 12).is_ok());
}

#[test]
fn balanced_ctrl_c_and_only_memory_formats() {
    let keys = copy_chord().map(|i| unsafe { (i.Anonymous.ki.wVk, i.Anonymous.ki.dwFlags) });
    assert_eq!(keys, [(17, 0), (67, 0), (67, 2), (17, 2)]);
    for id in [2, 3, 9, 14, 0x200] {
        assert!(!supported(id));
    }
    for id in [TEXT, DIB, FILES, DIB_V5] {
        assert!(supported(id));
    }
}
