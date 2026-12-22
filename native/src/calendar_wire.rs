use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyBytes;

#[pyfunction]
pub fn pack_pixels<'py>(
    py: Python<'py>,
    raw: &[u8],
    width: usize,
) -> PyResult<Bound<'py, PyBytes>> {
    if !matches!((width, raw.len()), (300, 15200) | (400, 15000)) {
        return Err(PyValueError::new_err("Invalid framebuffer size"));
    }
    let mut pixels: Vec<u8> = raw.iter().map(|byte| !byte).collect();
    if width == 300 {
        for row in pixels.as_chunks_mut::<38>().0 {
            row[37] &= 0xf0;
        }
    }
    Ok(PyBytes::new(py, &pixels))
}

fn transfer<'py>(
    py: Python<'py>,
    data: &[u8],
    id: u32,
    chunk: usize,
    frame: Option<(u32, u8)>,
) -> PyResult<Vec<Bound<'py, PyBytes>>> {
    if chunk == 0 {
        return Err(PyValueError::new_err("Chunk size must be positive"));
    }
    let kind = if frame.is_some() { 1 } else { 5 };
    let mut packet = vec![kind];
    packet.extend(id.to_le_bytes());
    packet.extend((data.len() as u32).to_le_bytes());
    packet.extend(crc32fast::hash(data).to_le_bytes());
    if let Some((epoch, flags)) = frame {
        packet.extend(epoch.to_le_bytes());
        packet.push(flags);
    }
    let mut result = vec![PyBytes::new(py, &packet)];
    packet[0] = kind + 1;
    for (index, part) in data.chunks(chunk).enumerate() {
        packet.truncate(5);
        let offset = index * chunk;
        if frame.is_some() {
            packet.extend((offset as u16).to_le_bytes());
        } else {
            packet.extend((offset as u32).to_le_bytes());
        }
        packet.extend(part);
        result.push(PyBytes::new(py, &packet));
    }
    packet.truncate(5);
    packet[0] = kind + 2;
    result.push(PyBytes::new(py, &packet));
    Ok(result)
}

#[pyfunction]
#[allow(clippy::too_many_arguments)] // Mirrors the existing BLE protocol entry point.
pub fn frame_packets<'py>(
    py: Python<'py>,
    data: &[u8],
    id: u32,
    epoch: u32,
    persist: bool,
    chunk: usize,
    rotation: u8,
    dark: bool,
) -> PyResult<Vec<Bound<'py, PyBytes>>> {
    let size = if rotation % 2 == 1 { 15000 } else { 15200 };
    if rotation > 3 || data.len() != size {
        return Err(PyValueError::new_err("Invalid framebuffer size"));
    }
    let flags = u8::from(persist) | (rotation << 1) | (u8::from(dark) << 3);
    transfer(py, data, id, chunk, Some((epoch, flags)))
}

#[pyfunction]
pub fn snapshot_packets<'py>(
    py: Python<'py>,
    data: &[u8],
    id: u32,
    chunk: usize,
) -> PyResult<Vec<Bound<'py, PyBytes>>> {
    if data.is_empty() || data.len() > 128 * 1024 {
        return Err(PyValueError::new_err("Invalid reminder snapshot size"));
    }
    transfer(py, data, id, chunk, None)
}
