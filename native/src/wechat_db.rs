//! Atomic WeChat writes. Message encryption and network I/O happen outside
//! these transactions; SQLite stores the original opaque encrypted blobs.
use rusqlite::{params, Connection, Result, TransactionBehavior};

pub fn publish(db: &mut Connection, key: &str, account: &str, parts: Vec<Vec<u8>>) -> Result<bool> {
    let tx = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
    let claimed = tx.execute(
        "UPDATE wechat_jobs SET reply='news-ready'
         WHERE key=? AND account=? AND route='news' AND reply IS NULL",
        [key, account],
    )?;
    if claimed == 1 {
        let mut insert =
            tx.prepare_cached("INSERT INTO wechat_news_parts(key,part,body) VALUES (?,?,?)")?;
        for (index, blob) in parts.iter().enumerate() {
            insert.execute(params![key, index, blob])?;
        }
    }
    tx.commit()?;
    Ok(claimed == 1)
}

pub fn sent(db: &mut Connection, key: &str, part: i64) -> Result<()> {
    let tx = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
    let changed = tx.execute(
        "UPDATE wechat_news_parts SET sent=1 WHERE key=? AND part=? AND sent=0",
        params![key, part],
    )?;
    if changed != 0 {
        // Late, duplicate and out-of-order acknowledgements never move the
        // persisted counter backwards or deliver an unfinished job.
        tx.execute(
            "UPDATE wechat_jobs SET
                sent_parts=(SELECT count(*) FROM wechat_news_parts WHERE key=?1 AND sent=1),
                delivered=NOT EXISTS(SELECT 1 FROM wechat_news_parts WHERE key=?1 AND sent=0)
             WHERE key=?1 AND route='news'",
            [key],
        )?;
    }
    tx.commit()
}

pub fn finish(
    db: &mut Connection,
    key: &str,
    reply: &str,
    account: &str,
    session: &str,
) -> Result<()> {
    let tx = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
    let changed = tx.execute(
        "UPDATE wechat_jobs SET reply=? WHERE key=? AND account=? AND route='calendar' AND reply IS NULL",
        [reply, key, account],
    )?;
    if changed == 1 {
        tx.execute(
            "INSERT OR REPLACE INTO wechat_sessions VALUES (?,?)",
            [account, session],
        )?;
    }
    tx.commit()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn queue() -> Connection {
        let db = Connection::open_in_memory().unwrap();
        db.execute_batch("
            CREATE TABLE wechat_jobs(key TEXT PRIMARY KEY, account TEXT, route TEXT, reply TEXT,
                sent_parts INTEGER DEFAULT 0, delivered INTEGER DEFAULT 0);
            CREATE TABLE wechat_news_parts(key TEXT, part INTEGER, body BLOB, sent INTEGER DEFAULT 0,
                PRIMARY KEY(key,part));
            CREATE TABLE wechat_sessions(account TEXT PRIMARY KEY, body TEXT);
            INSERT INTO wechat_jobs(key,account,route) VALUES ('n','a','news'), ('c','a','calendar');
        ").unwrap();
        db
    }

    #[test]
    fn parts_are_published_once_and_acknowledged_independently() {
        let mut db = queue();
        let parts = vec![vec![0, 255], vec![1]];
        assert!(!publish(&mut db, "n", "b", parts.clone()).unwrap());
        assert!(publish(&mut db, "n", "a", parts.clone()).unwrap());
        assert!(!publish(&mut db, "n", "a", parts).unwrap());
        let state = |db: &Connection| {
            db.query_row(
                "SELECT sent_parts, delivered FROM wechat_jobs WHERE key='n'",
                [],
                |r| Ok((r.get::<_, i32>(0)?, r.get::<_, i32>(1)?)),
            )
            .unwrap()
        };
        for part in [1, 1, 99] {
            sent(&mut db, "n", part).unwrap();
        }
        assert_eq!(state(&db), (1, 0));
        sent(&mut db, "n", 0).unwrap();
        sent(&mut db, "n", 0).unwrap();
        assert_eq!(state(&db), (2, 1));
    }

    #[test]
    fn failed_part_insert_leaves_job_pending() {
        let mut db = queue();
        db.execute_batch(
            "CREATE TRIGGER reject BEFORE INSERT ON wechat_news_parts
            WHEN NEW.part=1 BEGIN SELECT RAISE(ABORT,'test'); END;",
        )
        .unwrap();
        assert!(publish(&mut db, "n", "a", vec![vec![1], vec![2]]).is_err());
        assert_eq!(
            db.query_row("SELECT count(*) FROM wechat_news_parts", [], |r| r
                .get::<_, i32>(0))
                .unwrap(),
            0
        );
        assert!(publish(&mut db, "n", "a", vec![vec![1]]).unwrap());
    }

    #[test]
    fn stale_command_cannot_replace_a_newer_session() {
        let mut db = queue();
        finish(&mut db, "c", "bad", "other", "wrong").unwrap();
        finish(&mut db, "c", "ok", "a", "first").unwrap();
        finish(&mut db, "c", "late", "a", "wrong").unwrap();
        assert_eq!(
            db.query_row("SELECT body FROM wechat_sessions", [], |r| r
                .get::<_, String>(0))
                .unwrap(),
            "first"
        );
    }
}
