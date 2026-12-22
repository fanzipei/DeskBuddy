use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict};

#[pyclass(module = "deskbuddy._native")]
pub struct FrameDecoder {
    pending: Vec<u8>,
    // Bytes already checked for a delimiter on earlier notifications.
    scanned: usize,
    #[pyo3(get, set)]
    maximum: usize,
}

#[pymethods]
impl FrameDecoder {
    #[new]
    #[pyo3(signature = (maximum=200_000))]
    fn new(maximum: usize) -> Self {
        Self {
            pending: Vec::new(),
            scanned: 0,
            maximum,
        }
    }

    #[getter]
    fn buffer<'py>(&self, py: Python<'py>) -> Bound<'py, PyBytes> {
        PyBytes::new(py, &self.pending)
    }

    fn feed<'py>(&mut self, py: Python<'py>, data: Vec<u8>) -> PyResult<Vec<Bound<'py, PyDict>>> {
        if data.len() > self.maximum.saturating_sub(self.pending.len()) {
            self.pending.clear();
            self.scanned = 0;
            return Err(PyValueError::new_err("BLE frame exceeds the limit"));
        }
        self.pending.extend_from_slice(&data);
        let mut messages = Vec::new();
        let mut start = 0;
        for end in self.scanned..self.pending.len() {
            if self.pending[end] != b'\n' {
                continue;
            }
            if end != start {
                let message = decode(py, &self.pending[start..end]);
                if message.is_err() {
                    self.pending.drain(..=end);
                    self.scanned = 0;
                }
                messages.push(message?);
            }
            start = end + 1;
        }
        self.pending.drain(..start);
        self.scanned = self.pending.len();
        Ok(messages)
    }
}

fn decode<'py>(py: Python<'py>, line: &[u8]) -> PyResult<Bound<'py, PyDict>> {
    // Keep CPython's exact UTF-8 errors and integer/JSON semantics.
    let text = PyBytes::new(py, line).call_method0("decode")?;
    py.import("json")?
        .call_method1("loads", (text,))?
        .cast_into::<PyDict>()
        .map_err(|_| PyValueError::new_err("BLE message must be an object"))
}

#[pyfunction]
pub fn request_chunks<'py>(
    py: Python<'py>,
    payload: &[u8],
    mtu: i32,
) -> PyResult<Vec<Bound<'py, PyBytes>>> {
    if payload.len() > 16384 {
        return Err(PyValueError::new_err("请求过长，请缩短文字后重试。"));
    }
    let size = mtu.clamp(23, 183) as usize - 3;
    Ok(payload
        .chunks(size)
        .map(|part| PyBytes::new(py, part))
        .collect())
}
