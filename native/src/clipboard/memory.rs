//! Only whitelisted HGLOBAL formats are copied. COM and GDI handles
//! are owned by their providers and must never be freed or serialized.
use std::{ptr, slice, thread::sleep, time::Duration};
use windows_sys::Win32::{
    Foundation::*,
    System::{DataExchange::*, Memory::*},
};

pub type Result<T> = std::result::Result<T, &'static str>;
pub const TEXT: u32 = 13;
pub const FILES: u32 = 15;
pub const DIB: u32 = 8;
pub const DIB_V5: u32 = 17;
pub const MAX_BYTES: usize = 32 * 1024 * 1024;

pub struct Clipboard(());
impl Clipboard {
    pub fn open(owner: HWND) -> Result<Self> {
        for _ in 0..15 {
            if unsafe { OpenClipboard(owner) } != 0 {
                return Ok(Self(()));
            }
            sleep(Duration::from_millis(20));
        }
        Err("剪贴板暂时被占用，请重试。")
    }

    pub fn read(&self, format: u32, limit: usize) -> Result<Option<Vec<u8>>> {
        unsafe {
            let handle = GetClipboardData(format);
            if handle.is_null() {
                return Ok(None);
            }
            read_block(handle, limit).map(Some)
        }
    }

    pub fn text(&self) -> Result<String> {
        Ok(self
            .read(TEXT, MAX_BYTES)?
            .map(|bytes| unicode_text(&bytes))
            .unwrap_or_default())
    }
}
impl Drop for Clipboard {
    fn drop(&mut self) {
        unsafe {
            CloseClipboard();
        }
    }
}

fn unicode_text(bytes: &[u8]) -> String {
    let units = bytes
        .as_chunks::<2>()
        .0
        .iter()
        .map(|b| u16::from_le_bytes([b[0], b[1]]))
        .take_while(|&unit| unit != 0);
    char::decode_utf16(units)
        .map(|c| c.unwrap_or(char::REPLACEMENT_CHARACTER))
        .collect()
}

// A pending replacement is ours until SetClipboardData succeeds.
pub struct Replacement(u32, HGLOBAL);
impl Replacement {
    pub fn new(format: u32, bytes: &[u8]) -> Result<Self> {
        unsafe {
            let handle = GlobalAlloc(GMEM_MOVEABLE | GMEM_ZEROINIT, bytes.len());
            if handle.is_null() {
                return Err("无法分配剪贴板内存。");
            }
            let pending = Self(format, handle);
            let buffer = GlobalLock(handle);
            if buffer.is_null() {
                return Err("无法恢复剪贴板。");
            }
            ptr::copy_nonoverlapping(bytes.as_ptr(), buffer.cast(), bytes.len());
            GlobalUnlock(handle);
            Ok(pending)
        }
    }

    pub fn publish(mut self, _guard: &Clipboard) -> Result<()> {
        unsafe {
            if SetClipboardData(self.0, self.1).is_null() {
                return Err("无法恢复剪贴板。");
            }
            self.1 = ptr::null_mut();
        }
        Ok(())
    }
}
impl Drop for Replacement {
    fn drop(&mut self) {
        if !self.1.is_null() {
            unsafe {
                GlobalFree(self.1);
            }
        }
    }
}

#[test]
fn decode_through_first_null_even_with_padded_allocation() {
    let mut bytes: Vec<_> = "会议📅\r\n下一行\0忽略"
        .encode_utf16()
        .flat_map(u16::to_le_bytes)
        .collect();
    bytes.push(0);
    assert_eq!(unicode_text(&bytes), "会议📅\r\n下一行");
}

unsafe fn read_block(handle: HGLOBAL, limit: usize) -> Result<Vec<u8>> {
    let n = GlobalSize(handle);
    if n == 0 {
        return Err("无法读取剪贴板格式。");
    }
    if n > limit {
        return Err("剪贴板内容过大，请缩小选区后重试。");
    }
    let data = GlobalLock(handle);
    if data.is_null() {
        return Err("无法读取剪贴板，请重试。");
    }
    // The allocation is locked for this copy only. Never retain a
    // borrowed slice across unlock or clipboard close.
    let bytes = slice::from_raw_parts(data.cast::<u8>(), n).to_vec();
    GlobalUnlock(handle);
    Ok(bytes)
}

#[test]
fn owned_global_memory_round_trip_obeys_size_limit() {
    let original = b"synthetic\0";
    let item = Replacement::new(TEXT, original).unwrap();
    unsafe {
        assert!(read_block(item.1, 2).is_err());
        let bytes = read_block(item.1, MAX_BYTES).unwrap();
        assert!(bytes.starts_with(original));
    }
}
