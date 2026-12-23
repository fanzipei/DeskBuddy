//! Calendar writes and their history / replay receipts have one commit point.
//! Event validation stays shared with the editor and the Python fallback.
use crate::database::db_error;
use pyo3::{exceptions::PyValueError, prelude::*};
use rusqlite::{params, Connection, OptionalExtension, Transaction, TransactionBehavior};
use serde_json::Value;
use std::collections::{HashMap, HashSet};

pub fn setup(db: &mut Connection) -> rusqlite::Result<()> {
    db.pragma_update(None, "journal_mode", "WAL")?;
    let tx = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
    tx.execute_batch("
        CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY, time TEXT, before_json TEXT, after_json TEXT);
        CREATE TABLE IF NOT EXISTS reminders(key TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS device_actions(action TEXT PRIMARY KEY, event_id TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS command_receipts(key TEXT PRIMARY KEY, result TEXT NOT NULL);
    ")?;
    tx.commit()
}

pub fn events(db: &Connection) -> rusqlite::Result<Vec<String>> {
    let mut stmt = db.prepare_cached("SELECT body FROM events ORDER BY rowid")?;
    let rows = stmt.query_map([], |row| row.get(0))?;
    rows.collect()
}

fn corrupt() -> PyErr {
    PyValueError::new_err("日程或历史记录格式异常，未修改数据库。")
}

fn checked_id(event: &Value) -> PyResult<&str> {
    if !event["start"].is_string() || !event["title"].is_string() {
        return Err(corrupt());
    }
    event["id"].as_str().ok_or_else(corrupt)
}

fn load(tx: &Transaction<'_>) -> PyResult<Vec<Value>> {
    let mut statement = tx
        .prepare("SELECT id,body FROM events ORDER BY rowid")
        .map_err(db_error)?;
    let mut rows = statement.query([]).map_err(db_error)?;
    let mut values = Vec::new();
    while let Some(row) = rows.next().map_err(db_error)? {
        let id: String = row.get(0).map_err(db_error)?;
        let body: String = row.get(1).map_err(db_error)?;
        let value = serde_json::from_str(&body).map_err(|_| corrupt())?;
        if checked_id(&value)? != id {
            return Err(corrupt());
        }
        values.push(value);
    }
    Ok(values)
}

fn history(
    tx: &Transaction<'_>,
    timestamp: &str,
    before: &[Value],
    after: &[Value],
) -> PyResult<()> {
    tx.execute(
        "INSERT INTO history(time,before_json,after_json) VALUES (?,?,?)",
        params![
            timestamp,
            serde_json::to_string(before).map_err(|_| corrupt())?,
            serde_json::to_string(after).map_err(|_| corrupt())?
        ],
    )
    .map_err(db_error)?;
    Ok(())
}

fn decode_events(raw: &str) -> PyResult<Vec<Value>> {
    let events: Vec<Value> = serde_json::from_str(raw).map_err(|_| corrupt())?;
    let mut ids = HashSet::new();
    for event in &events {
        if !ids.insert(checked_id(event)?) {
            return Err(corrupt());
        }
    }
    Ok(events)
}

fn update(tx: &Transaction<'_>, before: &[Value], after: &[Value]) -> PyResult<()> {
    let mut original = HashMap::new();
    for event in before {
        original.insert(checked_id(event)?, event);
    }
    let mut save = tx
        .prepare_cached(
            "INSERT INTO events(id,body) VALUES (?,?)
        ON CONFLICT(id) DO UPDATE SET body=excluded.body",
        )
        .map_err(db_error)?;
    for event in after {
        let id = checked_id(event)?;
        if original.remove(id) != Some(event) {
            save.execute(params![id, event.to_string()])
                .map_err(db_error)?;
        }
    }
    for id in original.keys() {
        tx.execute("DELETE FROM events WHERE id=?", [id])
            .map_err(db_error)?;
    }
    Ok(())
}

pub fn apply(
    db: &mut Connection,
    timestamp: &str,
    key: Option<&str>,
    plan: impl FnOnce(Vec<String>) -> PyResult<(Option<String>, String)>,
) -> PyResult<String> {
    let tx = db
        .transaction_with_behavior(TransactionBehavior::Immediate)
        .map_err(db_error)?;
    if let Some(key) = key {
        if let Some(saved) = tx
            .query_row(
                "SELECT result FROM command_receipts WHERE key=?",
                [key],
                |row| row.get(0),
            )
            .optional()
            .map_err(db_error)?
        {
            tx.commit().map_err(db_error)?;
            return Ok(saved);
        }
    }
    let before = load(&tx)?;
    let (proposed, result) = plan(before.iter().map(Value::to_string).collect())?;
    if let Some(raw) = proposed {
        let after = decode_events(&raw)?;
        update(&tx, &before, &after)?;
        history(&tx, timestamp, &before, &after)?;
    }
    if let Some(key) = key {
        tx.execute(
            "INSERT INTO command_receipts(key,result) VALUES (?,?)",
            [key, &result],
        )
        .map_err(db_error)?;
    }
    tx.commit().map_err(db_error)?;
    Ok(result)
}

pub fn device_delete(
    db: &mut Connection,
    timestamp: &str,
    action: &str,
    id: &str,
) -> PyResult<Option<String>> {
    let tx = db
        .transaction_with_behavior(TransactionBehavior::Immediate)
        .map_err(db_error)?;
    let inserted = tx
        .execute(
            "INSERT OR IGNORE INTO device_actions(action,event_id) VALUES (?,?)",
            [action, id],
        )
        .map_err(db_error)?;
    let mut removed = None;
    if inserted == 1 {
        let mut events = load(&tx)?;
        if let Some(pos) = events.iter().position(|v| v["id"] == id) {
            let before = events.clone();
            removed = Some(events.remove(pos).to_string());
            tx.execute("DELETE FROM events WHERE id=?", [id])
                .map_err(db_error)?;
            history(&tx, timestamp, &before, &events)?;
        }
    }
    tx.commit().map_err(db_error)?;
    Ok(removed)
}

pub fn undo(db: &mut Connection) -> PyResult<bool> {
    let tx = db
        .transaction_with_behavior(TransactionBehavior::Immediate)
        .map_err(db_error)?;
    let row: Option<(i64, String)> = tx
        .query_row(
            "SELECT id,before_json FROM history ORDER BY id DESC LIMIT 1",
            [],
            |row| Ok((row.get(0)?, row.get(1)?)),
        )
        .optional()
        .map_err(db_error)?;
    if let Some((id, raw)) = row {
        let previous = decode_events(&raw)?;
        // A restore must also recover the old row order, used by draft numbering.
        tx.execute("DELETE FROM events", []).map_err(db_error)?;
        {
            let mut insert = tx
                .prepare_cached("INSERT INTO events(id,body) VALUES (?,?)")
                .map_err(db_error)?;
            for event in previous {
                insert
                    .execute(params![checked_id(&event)?, event.to_string()])
                    .map_err(db_error)?;
            }
        }
        tx.execute("DELETE FROM history WHERE id=?", [id])
            .map_err(db_error)?;
        tx.commit().map_err(db_error)?;
        return Ok(true);
    }
    tx.commit().map_err(db_error)?;
    Ok(false)
}

pub fn claim_reminders(db: &mut Connection, keys: &[String]) -> rusqlite::Result<Vec<usize>> {
    if keys.is_empty() {
        return Ok(vec![]);
    }
    let tx = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
    let mut claimed = Vec::new();
    {
        let mut insert = tx.prepare_cached("INSERT OR IGNORE INTO reminders(key) VALUES (?)")?;
        for (index, key) in keys.iter().enumerate() {
            if insert.execute([key])? == 1 {
                claimed.push(index);
            }
        }
    }
    tx.commit()?;
    Ok(claimed)
}

#[cfg(test)]
mod tests {
    use super::*;

    const BODY: &str = r#"[{"id":"a","title":"会议","start":"2028-01-01T12:00:00+08:00"}]"#;

    #[test]
    fn replay_survives_undo() {
        let mut db = Connection::open_in_memory().unwrap();
        setup(&mut db).unwrap();
        apply(&mut db, "today", Some("wx"), |_| {
            Ok((Some(BODY.into()), "result".into()))
        })
        .unwrap();
        assert!(device_delete(&mut db, "today", "del", "a")
            .unwrap()
            .is_some());
        assert!(undo(&mut db).unwrap());
        assert!(device_delete(&mut db, "today", "del", "a")
            .unwrap()
            .is_none());
        assert_eq!(
            apply(&mut db, "today", Some("wx"), |_| panic!(
                "duplicate command"
            ))
            .unwrap(),
            "result"
        );
        assert_eq!(events(&db).unwrap().len(), 1);
        assert!(undo(&mut db).unwrap());
        assert!(!undo(&mut db).unwrap());
    }

    #[test]
    fn duplicate_reminders_claimed_only_once() {
        let mut db = Connection::open_in_memory().unwrap();
        setup(&mut db).unwrap();
        let keys = ["a".to_owned(), "a".to_owned(), "b".to_owned()];
        assert_eq!(claim_reminders(&mut db, &keys).unwrap(), vec![0, 2]);
        assert!(claim_reminders(&mut db, &keys).unwrap().is_empty());
    }
}
