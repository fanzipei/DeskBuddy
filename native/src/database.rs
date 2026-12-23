//! SQLite boundary shared by calendar, WeChat inbox and one-time import.
//! Each connection belongs to its creating thread. Blocking operations release
//! the GIL so another DeskBuddy thread can finish its transaction.
use pyo3::{
    exceptions::{PyTypeError, PyValueError},
    prelude::*,
    types::{PyBytes, PyTuple},
    IntoPyObjectExt,
};
use rusqlite::{
    backup::{Backup, StepResult},
    params_from_iter,
    types::Value,
    Connection, Error, ErrorCode, OpenFlags,
};
use std::{
    path::PathBuf,
    sync::Mutex,
    thread::{self, ThreadId},
    time::{Duration, Instant},
};

pyo3::import_exception!(sqlite3, IntegrityError);
pyo3::import_exception!(sqlite3, OperationalError);
pyo3::import_exception!(sqlite3, ProgrammingError);

pub(crate) fn db_error(error: Error) -> PyErr {
    let message = error.to_string();
    if error.sqlite_error_code() == Some(ErrorCode::ConstraintViolation) {
        IntegrityError::new_err(message)
    } else {
        OperationalError::new_err(message)
    }
}

fn open(path: PathBuf, create: bool, timeout_ms: u64) -> rusqlite::Result<Connection> {
    let mut flags = OpenFlags::SQLITE_OPEN_READ_WRITE | OpenFlags::SQLITE_OPEN_NO_MUTEX;
    if create {
        flags |= OpenFlags::SQLITE_OPEN_CREATE;
    }
    let db = Connection::open_with_flags(path, flags)?;
    db.busy_timeout(Duration::from_millis(timeout_ms))?;
    Ok(db)
}

fn argument(item: Bound<'_, PyAny>) -> PyResult<Value> {
    if item.is_none() {
        return Ok(Value::Null);
    }
    if let Ok(data) = item.cast::<PyBytes>() {
        return Ok(Value::Blob(data.as_bytes().to_vec()));
    }
    if let Ok(text) = item.extract::<String>() {
        return Ok(Value::Text(text));
    }
    if let Ok(n) = item.extract::<i64>() {
        return Ok(Value::Integer(n));
    }
    if let Ok(n) = item.extract::<f64>() {
        return Ok(Value::Real(n));
    }
    Err(PyTypeError::new_err("Unsupported SQLite parameter"))
}

fn to_python(py: Python<'_>, item: Value) -> PyResult<Py<PyAny>> {
    match item {
        Value::Null => Ok(py.None()),
        Value::Integer(n) => n.into_py_any(py),
        Value::Real(n) => n.into_py_any(py),
        Value::Text(s) => s.into_py_any(py),
        Value::Blob(data) => Ok(PyBytes::new(py, &data).into_any().unbind()),
    }
}

fn run(
    db: &mut Connection,
    sql: &str,
    params: Vec<Value>,
) -> rusqlite::Result<(Vec<Vec<Value>>, i64)> {
    // Match sqlite3's implicit transaction for writes. SELECT, PRAGMA and
    // explicit BEGIN must not open a second transaction.
    let op = sql
        .split_whitespace()
        .next()
        .unwrap_or_default()
        .to_ascii_uppercase();
    let write = matches!(op.as_str(), "INSERT" | "REPLACE" | "UPDATE" | "DELETE");
    if write && db.is_autocommit() {
        db.execute_batch("BEGIN")?;
    }
    let mut statement = db.prepare(sql)?;
    let columns = statement.column_count();
    if columns == 0 {
        let changed = statement.execute(params_from_iter(params))?;
        return Ok((vec![], if write { changed as i64 } else { -1 }));
    }
    let rows = statement
        .query_map(params_from_iter(params), |row| {
            (0..columns)
                .map(|i| row.get(i))
                .collect::<rusqlite::Result<Vec<Value>>>()
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    Ok((rows, -1))
}

// A Python reference cycle can be collected by a different thread. Permit
// finalization there, but enforce sqlite3's same-thread rule for operations.
#[pyclass]
pub struct Database {
    owner: ThreadId,
    connection: Mutex<Option<Connection>>,
}

impl Database {
    fn owned(&mut self) -> PyResult<&mut Option<Connection>> {
        if self.owner != thread::current().id() {
            return Err(ProgrammingError::new_err(
                "SQLite connection belongs to another thread",
            ));
        }
        self.connection
            .get_mut()
            .map_err(|_| OperationalError::new_err("Database unavailable"))
    }

    fn conn(&mut self) -> PyResult<&mut Connection> {
        self.owned()?
            .as_mut()
            .ok_or_else(|| ProgrammingError::new_err("Database is closed"))
    }
}

type Rows = (Vec<Py<PyTuple>>, i64);

#[pymethods]
impl Database {
    #[new]
    fn new(py: Python<'_>, path: PathBuf, create: bool, timeout_ms: u64) -> PyResult<Self> {
        if timeout_ms > i32::MAX as u64 {
            return Err(PyValueError::new_err("Invalid database timeout"));
        }
        let db = py
            .detach(move || open(path, create, timeout_ms))
            .map_err(db_error)?;
        Ok(Self {
            owner: thread::current().id(),
            connection: Mutex::new(Some(db)),
        })
    }

    fn close(&mut self, py: Python<'_>) -> PyResult<()> {
        let connection = self.owned()?.take();
        py.detach(move || drop(connection));
        Ok(())
    }

    fn query(&mut self, py: Python<'_>, sql: &str, args: &Bound<'_, PyTuple>) -> PyResult<Rows> {
        let params = args.iter().map(argument).collect::<PyResult<Vec<_>>>()?;
        let db = self.conn()?;
        let (rows, count) = py.detach(move || run(db, sql, params)).map_err(db_error)?;
        let result = rows
            .into_iter()
            .map(|row| {
                let values = row
                    .into_iter()
                    .map(|v| to_python(py, v))
                    .collect::<PyResult<Vec<_>>>()?;
                Ok(PyTuple::new(py, values)?.unbind())
            })
            .collect::<PyResult<_>>()?;
        Ok((result, count))
    }

    fn script(&mut self, py: Python<'_>, sql: &str) -> PyResult<()> {
        let db = self.conn()?;
        py.detach(move || db.execute_batch(sql)).map_err(db_error)
    }

    fn finish(&mut self, py: Python<'_>, commit: bool) -> PyResult<()> {
        let db = self.conn()?;
        py.detach(move || {
            if db.is_autocommit() {
                return Ok(());
            }
            if !commit {
                return db.execute_batch("ROLLBACK");
            }
            if let Err(error) = db.execute_batch("COMMIT") {
                let _ = db.execute_batch("ROLLBACK");
                return Err(error);
            }
            Ok(())
        })
        .map_err(db_error)
    }

    fn publish_news(
        &mut self,
        py: Python<'_>,
        key: &str,
        account: &str,
        parts: Vec<Vec<u8>>,
    ) -> PyResult<bool> {
        if parts.is_empty() {
            return Err(PyValueError::new_err("新闻回复不能为空。"));
        }
        let db = self.conn()?;
        py.detach(move || crate::wechat_db::publish(db, key, account, parts))
            .map_err(db_error)
    }

    fn news_sent(&mut self, py: Python<'_>, key: &str, part: i64) -> PyResult<()> {
        let db = self.conn()?;
        py.detach(move || crate::wechat_db::sent(db, key, part))
            .map_err(db_error)
    }

    fn finish_reply(
        &mut self,
        py: Python<'_>,
        key: &str,
        reply: &str,
        account: &str,
        session: &str,
    ) -> PyResult<()> {
        let db = self.conn()?;
        py.detach(move || crate::wechat_db::finish(db, key, reply, account, session))
            .map_err(db_error)
    }

    fn calendar_setup(&mut self, py: Python<'_>) -> PyResult<()> {
        let db = self.conn()?;
        py.detach(move || crate::calendar_db::setup(db))
            .map_err(db_error)
    }

    fn event_rows(&mut self, py: Python<'_>) -> PyResult<Vec<String>> {
        let db = self.conn()?;
        py.detach(move || crate::calendar_db::events(db))
            .map_err(db_error)
    }

    fn calendar_apply(
        &mut self,
        py: Python<'_>,
        timestamp: &str,
        plan: Py<PyAny>,
        receipt: Option<&str>,
    ) -> PyResult<String> {
        let db = self.conn()?;
        py.detach(move || {
            crate::calendar_db::apply(db, timestamp, receipt, |before| {
                Python::attach(|py| plan.call1(py, (before,))?.extract(py))
            })
        })
    }

    fn device_delete(
        &mut self,
        py: Python<'_>,
        timestamp: &str,
        action: &str,
        event: &str,
    ) -> PyResult<Option<String>> {
        let db = self.conn()?;
        py.detach(move || crate::calendar_db::device_delete(db, timestamp, action, event))
    }

    fn undo(&mut self, py: Python<'_>) -> PyResult<bool> {
        let db = self.conn()?;
        py.detach(move || crate::calendar_db::undo(db))
    }

    fn claim_reminders(&mut self, py: Python<'_>, keys: Vec<String>) -> PyResult<Vec<usize>> {
        let db = self.conn()?;
        py.detach(move || crate::calendar_db::claim_reminders(db, &keys))
            .map_err(db_error)
    }
}

/// Read-only online backup includes committed WAL pages. Never silently
/// create a missing import source or wait forever on a busy database.
#[pyfunction]
pub fn backup_database(py: Python<'_>, source: PathBuf, target: PathBuf) -> PyResult<()> {
    py.detach(move || {
        let src = Connection::open_with_flags(source, OpenFlags::SQLITE_OPEN_READ_ONLY)?;
        let mut dst = open(target, true, 5000)?;
        let backup = Backup::new(&src, &mut dst)?;
        let start = Instant::now();
        loop {
            match backup.step(256)? {
                StepResult::Done => return Ok(()),
                _ if start.elapsed() >= Duration::from_secs(60) => {
                    return Err(Error::SqliteFailure(
                        rusqlite::ffi::Error::new(rusqlite::ffi::SQLITE_BUSY),
                        Some("数据库备份超时".into()),
                    ))
                }
                StepResult::More => continue,
                _ => std::thread::sleep(Duration::from_millis(25)),
            }
        }
    })
    .map_err(db_error)
}
