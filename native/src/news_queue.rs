use pyo3::prelude::*;
use std::{cmp::Reverse, collections::HashSet};

type Key = (String, String, Vec<(String, String)>);
type Story = (i64, Key);

#[pyfunction]
pub fn merge_feeds(hn: Vec<Story>, gdelt: Vec<Story>, limit: usize) -> Vec<(usize, usize)> {
    let mut feeds = [hn, gdelt].map(|rows| {
        let mut indexed: Vec<_> = rows.into_iter().enumerate().collect();
        indexed.sort_by_key(|(_, row)| Reverse(row.0));
        indexed.into_iter()
    });
    let mut seen = HashSet::new();
    let mut result = Vec::new();
    while result.len() < limit {
        let start = result.len();
        for (source, feed) in feeds.iter_mut().enumerate() {
            for (i, (_, key)) in feed.by_ref() {
                if seen.insert(key) {
                    result.push((source, i));
                    break;
                }
            }
            if result.len() == limit {
                break;
            }
        }
        if start == result.len() {
            break;
        }
    }
    result
}

// Select by priority but display in the original order. Pinned items form
// the prefix and consume capacity before any read/unread comparisons.
#[pyfunction]
pub fn retained_news(ids: Vec<u64>, pinned: usize, read: HashSet<u64>, limit: usize) -> Vec<usize> {
    let rest = &ids[pinned.min(ids.len())..];
    let keep: HashSet<_> = rest
        .iter()
        .filter(|id| !read.contains(id))
        .chain(rest.iter().filter(|id| read.contains(id)))
        .take(limit.saturating_sub(pinned))
        .collect();
    (0..ids.len())
        .filter(|&i| i < pinned || keep.contains(&ids[i]))
        .take(limit)
        .collect()
}

#[pyfunction]
pub fn merge_read(
    mut previous: Vec<u64>,
    incoming: Vec<u64>,
    active: HashSet<u64>,
) -> Option<Vec<u64>> {
    let mut known: HashSet<_> = previous.iter().copied().collect();
    let count = previous.len();
    previous.extend(
        incoming
            .into_iter()
            .filter(|id| *id > 0 && known.insert(*id)),
    );
    if previous.len() == count {
        return None;
    }
    let cutoff = previous.len().saturating_sub(4096);
    Some(
        previous
            .into_iter()
            .enumerate()
            .filter_map(|(i, id)| (i >= cutoff || active.contains(&id)).then_some(id))
            .collect(),
    )
}

#[test]
fn pinned_then_unread() {
    assert_eq!(
        retained_news(vec![9, 5, 6, 7], 1, HashSet::from([9, 5]), 3),
        [0, 2, 3]
    );
    assert_eq!(merge_read(vec![1], vec![1, 1], HashSet::new()), None);
}
