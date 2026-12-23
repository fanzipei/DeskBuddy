//! Clipboard formats in composer priority order. The header is one JSON line,
//! followed by raw pixels or PNG bytes for images only.
use crate::memory::*;
use serde_json::{json, Value};
use std::ptr::null_mut;
use windows_sys::{
    core::w,
    Win32::{System::DataExchange::*, UI::Shell::DragQueryFileW},
};

type Paste = (Value, Vec<u8>);
const IMAGE_LIMIT: usize = 192 * 1024 * 1024;
const MAX_PIXELS: usize = 40_000_000;

fn dib(data: &[u8]) -> Option<Paste> {
    if data.len() < 40 {
        return None;
    }
    let u32_at = |i: usize| u32::from_le_bytes(data[i..i + 4].try_into().unwrap());
    let header = u32_at(0) as usize;
    let width = u32_at(4) as i32;
    let height = u32_at(8) as i32;
    let planes = u16::from_le_bytes([data[12], data[13]]);
    let bits = u16::from_le_bytes([data[14], data[15]]);
    let compression = u32_at(16);
    if !matches!(header, 40 | 108 | 124)
        || data.len() < header
        || width <= 0
        || height == 0
        || planes != 1
        || !matches!(bits, 24 | 32)
        || !matches!(compression, 0 | 3)
        || u32_at(32) != 0
    {
        return None;
    }
    let (w, h) = (width as usize, height.unsigned_abs() as usize);
    if w.checked_mul(h)? > MAX_PIXELS {
        return None;
    }
    let mut offset = header;
    let mut alpha = false;
    if compression == 3 {
        if bits != 32
            || data.len() < 52
            || (u32_at(40), u32_at(44), u32_at(48)) != (0xff0000, 0xff00, 0xff)
        {
            return None;
        }
        if header == 40 {
            offset += 12;
        } else {
            alpha = u32_at(52) == 0xff000000;
        }
    }
    let pixel = bits as usize / 8;
    let stride = (w * pixel).next_multiple_of(4);
    let source = data.get(offset..offset + h * stride)?;
    let mut rgba = Vec::with_capacity(w * h * 4);
    for y in 0..h {
        let row = if height > 0 { h - y - 1 } else { y };
        let start = row * stride;
        for bgr in source[start..start + w * pixel].chunks_exact(pixel) {
            rgba.extend_from_slice(&[bgr[2], bgr[1], bgr[0], if alpha { bgr[3] } else { 255 }]);
        }
    }
    Some((json!({"kind":"rgba","width":w,"height":h}), rgba))
}

fn png(data: &[u8]) -> bool {
    if !data.starts_with(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR") || data.len() < 24 {
        return false;
    }
    let w = u32::from_be_bytes(data[16..20].try_into().unwrap()) as usize;
    let h = u32::from_be_bytes(data[20..24].try_into().unwrap()) as usize;
    matches!(w.checked_mul(h), Some(1..=MAX_PIXELS))
}

pub fn read() -> Result<Paste> {
    let clipboard = Clipboard::open(null_mut())?;
    for name in [w!("PNG"), w!("image/png")] {
        let id = unsafe { RegisterClipboardFormatW(name) };
        if id != 0 {
            if let Some(bytes) = clipboard.read(id, IMAGE_LIMIT)? {
                if png(&bytes) {
                    return Ok((json!({"kind":"png"}), bytes));
                }
            }
        }
    }
    for id in [DIB_V5, DIB] {
        if let Some(bytes) = clipboard.read(id, IMAGE_LIMIT)? {
            if let Some(image) = dib(&bytes) {
                return Ok(image);
            }
        }
    }
    let files = unsafe { GetClipboardData(FILES) };
    if !files.is_null() {
        let count = unsafe { DragQueryFileW(files, u32::MAX, null_mut(), 0) };
        let mut paths = Vec::new();
        // Four slots plus one extra item to trigger the existing limit notice.
        for i in 0..count.min(5) {
            let len = unsafe { DragQueryFileW(files, i, null_mut(), 0) };
            if !(1..=32767).contains(&len) {
                continue;
            }
            let mut buffer = vec![0; len as usize + 1];
            if unsafe { DragQueryFileW(files, i, buffer.as_mut_ptr(), len + 1) } == len {
                paths.push(String::from_utf16_lossy(&buffer[..len as usize]));
            }
        }
        if !paths.is_empty() {
            return Ok((json!({"kind":"files","paths":paths}), Vec::new()));
        }
    }
    let text = clipboard.text()?;
    if !text.is_empty() {
        return Ok((json!({"kind":"text","text":text}), Vec::new()));
    }
    Ok((json!({"kind":"unsupported"}), Vec::new()))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample(height: i32) -> Vec<u8> {
        let mut data = vec![0; 40];
        data[0] = 40;
        data[4] = 1;
        data[8..12].copy_from_slice(&height.to_le_bytes());
        data[12] = 1;
        data[14] = 24;
        data.extend([1, 2, 3, 0, 4, 5, 6, 0]);
        data
    }

    #[test]
    fn dib_handles_padding_top_down_and_bottom_up() {
        assert_eq!(dib(&sample(2)).unwrap().1, [6, 5, 4, 255, 3, 2, 1, 255]);
        assert_eq!(dib(&sample(-2)).unwrap().1, [3, 2, 1, 255, 6, 5, 4, 255]);
        let mut data = sample(2);
        data[14] = 32;
        assert_eq!(dib(&data).unwrap().1[3], 255);
    }

    #[test]
    fn v5_bitfields_keep_alpha() {
        let mut data = vec![0; 124];
        data[0] = 124;
        data[4] = 1;
        data[8] = 1;
        data[12] = 1;
        data[14] = 32;
        data[16] = 3;
        data[42] = 255;
        data[45] = 255;
        data[48] = 255;
        data[55] = 255;
        data.extend([5, 10, 30, 90]);
        assert_eq!(dib(&data).unwrap().1, [30, 10, 5, 90]);
        data[42] = 0;
        assert!(dib(&data).is_none());
    }

    #[test]
    fn reject_truncated_and_oversized_images() {
        for len in 0..48 {
            assert!(dib(&sample(2)[..len]).is_none());
        }
        assert!(dib(&sample(i32::MIN)).is_none());
        assert!(!png(b"not a png"));
        assert!(!png(
            b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR\xff\xff\xff\xff\xff\xff\xff\xff"
        ));
    }
}
