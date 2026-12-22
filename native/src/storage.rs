use pyo3::prelude::*;
use std::{
    fs,
    io::Write,
    path::PathBuf,
    sync::atomic::{AtomicU64, Ordering},
};

static SEQUENCE: AtomicU64 = AtomicU64::new(0);

// Create exclusively beside the destination, so a failed write never truncates
// the previous snapshot or another writer's temporary file.
#[pyfunction]
pub fn save_snapshot(py: Python<'_>, path: PathBuf, data: &[u8]) -> PyResult<()> {
    py.detach(|| write_snapshot(path, data))?;
    Ok(())
}

fn write_snapshot(path: PathBuf, data: &[u8]) -> std::io::Result<()> {
    let (tmp, mut file) = loop {
        let serial = SEQUENCE.fetch_add(1, Ordering::Relaxed);
        let tmp = path.with_extension(format!("{}.{}.tmp", std::process::id(), serial));
        match fs::File::create_new(&tmp) {
            Ok(file) => break (tmp, file),
            Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => continue,
            Err(e) => return Err(e),
        }
    };
    let result = file.write_all(data).and_then(|_| file.sync_all());
    drop(file);
    result
        .and_then(|_| fs::rename(&tmp, path))
        .inspect_err(|_| {
            let _ = fs::remove_file(tmp);
        })
}
