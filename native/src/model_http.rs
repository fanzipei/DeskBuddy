//! Synchronous direct OpenAI requests. Each request owns its handles and releases
//! the Python GIL for the entire network operation. No redirects or ambient auth.
use pyo3::{
    exceptions::{PyConnectionError, PyTimeoutError, PyValueError},
    prelude::*,
    types::PyBytes,
};
use std::{
    ffi::c_void,
    ptr::{null, null_mut},
};
use windows_sys::Win32::{Foundation::GetLastError, Networking::WinHttp::*};

struct Handle(*mut c_void);
impl Drop for Handle {
    fn drop(&mut self) {
        unsafe {
            WinHttpCloseHandle(self.0);
        }
    }
}

fn check(ok: i32) -> Result<(), u32> {
    if ok == 0 {
        Err(unsafe { GetLastError() })
    } else {
        Ok(())
    }
}

fn handle(ptr: *mut c_void) -> Result<Handle, u32> {
    check((!ptr.is_null()) as i32)?;
    Ok(Handle(ptr))
}

fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain([0]).collect()
}

struct Request<'a> {
    host: &'a str,
    port: u16,
    secure: bool,
    path: &'a str,
    agent: &'a str,
    auth: &'a str,
    timeout: i32,
    body: Option<&'a [u8]>,
}

impl Request<'_> {
    fn send(&self) -> Result<(u32, Vec<u8>), u32> {
        let mut headers = String::from("Accept: application/json\r\n");
        if self.body.is_some() {
            headers.push_str("Content-Type: application/json\r\n");
        }
        if !self.auth.is_empty() {
            headers.push_str("Authorization: ");
            headers.push_str(self.auth);
            headers.push_str("\r\n");
        }
        let verb = if self.body.is_some() { "POST" } else { "GET" };
        let flags = if self.secure { WINHTTP_FLAG_SECURE } else { 0 };
        let disabled =
            WINHTTP_DISABLE_REDIRECTS | WINHTTP_DISABLE_COOKIES | WINHTTP_DISABLE_AUTHENTICATION;
        let body = self.body.unwrap_or_default();
        let len = body.len() as u32;
        // SAFETY: WinHTTP runs synchronously. Input buffers live through their
        // respective calls, the payload through ReceiveResponse, and handles
        // close in reverse order on all exits. TLS checks use OS defaults.
        unsafe {
            let session = handle(WinHttpOpen(
                wide(self.agent).as_ptr(),
                WINHTTP_ACCESS_TYPE_NO_PROXY,
                null(),
                null(),
                0,
            ))?;
            let connect = self.timeout.min(8000);
            check(WinHttpSetTimeouts(
                session.0,
                connect,
                connect,
                self.timeout,
                self.timeout,
            ))?;
            let server = handle(WinHttpConnect(
                session.0,
                wide(self.host).as_ptr(),
                self.port,
                0,
            ))?;
            let request = handle(WinHttpOpenRequest(
                server.0,
                wide(verb).as_ptr(),
                wide(self.path).as_ptr(),
                null(),
                null(),
                null(),
                flags,
            ))?;
            check(WinHttpSetOption(
                request.0,
                WINHTTP_OPTION_DISABLE_FEATURE,
                (&disabled as *const u32).cast(),
                4,
            ))?;
            check(WinHttpSetOption(
                request.0,
                WINHTTP_OPTION_RECEIVE_RESPONSE_TIMEOUT,
                (&self.timeout as *const i32).cast(),
                4,
            ))?;
            let ptr = if len == 0 {
                null()
            } else {
                body.as_ptr().cast()
            };
            check(WinHttpSendRequest(
                request.0,
                wide(&headers).as_ptr(),
                u32::MAX,
                ptr,
                len,
                len,
                0,
            ))?;
            check(WinHttpReceiveResponse(request.0, null_mut()))?;
            let mut status = 0u32;
            let mut size = 4;
            check(WinHttpQueryHeaders(
                request.0,
                WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                null(),
                (&mut status as *mut u32).cast(),
                &mut size,
                null_mut(),
            ))?;
            let limit = if !(200..300).contains(&status) {
                8192
            } else if self.body.is_some() {
                256 * 1024 + 1
            } else {
                1024 * 1024 + 1
            };
            let mut result = Vec::new();
            let mut buf = [0u8; 16384];
            while result.len() < limit {
                let mut received = 0;
                let chunk = buf.len().min(limit - result.len());
                check(WinHttpReadData(
                    request.0,
                    buf.as_mut_ptr().cast(),
                    chunk as u32,
                    &mut received,
                ))?;
                if received == 0 {
                    break;
                }
                result.extend_from_slice(&buf[..received as usize]);
            }
            Ok((status, result))
        }
    }
}

#[pyfunction]
pub fn model_http<'py>(
    py: Python<'py>,
    endpoint: (&str, u16, bool, &str),
    agent: &str,
    auth: &str,
    timeout_ms: i32,
    body: Option<&[u8]>,
) -> PyResult<(u32, Bound<'py, PyBytes>)> {
    let (host, port, secure, path) = endpoint;
    if host.is_empty()
        || !path.starts_with('/')
        || port == 0
        || timeout_ms <= 0
        || [host, path, agent, auth]
            .iter()
            .any(|v| v.chars().any(char::is_control))
        || body.is_some_and(|b| b.len() > u32::MAX as usize)
    {
        return Err(PyValueError::new_err(
            "模型请求参数无效，请检查地址和密钥。",
        ));
    }
    let request = Request {
        host,
        port,
        secure,
        path,
        agent,
        auth,
        timeout: timeout_ms,
        body,
    };
    let (status, bytes) = py.detach(|| request.send()).map_err(|code| {
        if code == ERROR_WINHTTP_TIMEOUT {
            PyTimeoutError::new_err("模型接口响应超时。")
        } else {
            PyConnectionError::new_err(format!("模型接口连接失败（WinHTTP {code}）。"))
        }
    })?;
    Ok((status, PyBytes::new(py, &bytes)))
}
