//! Current-user Windows Data Protection. No optional entropy or machine scope.
use pyo3::{exceptions::PyOSError, prelude::*, types::PyBytes};
use std::ptr::{null, null_mut};
use windows_sys::Win32::{Foundation::LocalFree, Security::Cryptography::*};

#[pyfunction]
pub fn dpapi<'py>(py: Python<'py>, data: &[u8], protect: bool) -> PyResult<Bound<'py, PyBytes>> {
    let source = CRYPT_INTEGER_BLOB {
        cbData: data
            .len()
            .try_into()
            .map_err(|_| PyOSError::new_err("DPAPI input too large"))?,
        pbData: data.as_ptr().cast_mut(),
    };
    let mut output = CRYPT_INTEGER_BLOB::default();
    // DPAPI only reads source, and allocates output with LocalAlloc.
    unsafe {
        let result = if protect {
            CryptProtectData(
                &source,
                null(),
                null(),
                null(),
                null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut output,
            )
        } else {
            CryptUnprotectData(
                &source,
                null_mut(),
                null(),
                null(),
                null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut output,
            )
        };
        if result == 0 {
            return Err(PyOSError::new_err("无法访问当前 Windows 用户的加密数据。"));
        }
        if output.pbData.is_null() {
            return Ok(PyBytes::new(py, &[]));
        }
        let bytes = std::slice::from_raw_parts_mut(output.pbData, output.cbData as usize);
        let value = PyBytes::new(py, bytes);
        if !protect {
            for byte in bytes {
                std::ptr::write_volatile(byte, 0)
            }
        }
        LocalFree(output.pbData.cast());
        Ok(value)
    }
}
