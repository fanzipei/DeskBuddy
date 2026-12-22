use pyo3::prelude::*;
use std::collections::{HashMap, HashSet};

/// Inputs are positions in the caller's de-duplicated list. Keep article IDs
/// and full article payloads on the Python side.
#[pyfunction]
pub fn mix_order(
    rows: Vec<(String, Option<String>)>,
    mut reserved: Vec<usize>,
    limit: usize,
) -> Vec<(usize, bool)> {
    reserved.retain(|&i| i < rows.len());
    let selected: HashSet<_> = reserved.iter().copied().collect();
    let mut topics = HashMap::new();
    let mut publishers = HashMap::new();
    for &i in &reserved {
        let (topic, publisher) = &rows[i];
        *topics.entry(topic).or_insert(0usize) += 1;
        *publishers.entry(publisher).or_insert(0usize) += 1;
    }
    let slots = limit.saturating_sub(reserved.len());
    let mut interest = Vec::new();
    let mut deferred = Vec::new();
    for (i, (topic, publisher)) in rows.iter().enumerate() {
        if interest.len() >= slots {
            break;
        }
        if selected.contains(&i) {
            continue;
        }
        let count = topics.entry(topic).or_default();
        let source = publishers.entry(publisher).or_default();
        if *count >= limit.div_ceil(3).max(2) || *source >= limit.div_ceil(4).max(2) {
            deferred.push(i);
        } else {
            interest.push(i);
            *count += 1;
            *source += 1;
        }
    }
    interest.extend(deferred.into_iter().take(slots - interest.len()));
    let mut known = interest.into_iter();
    let mut explore = reserved.into_iter();
    let mut result = Vec::new();
    while known.len() + explore.len() > 0 && result.len() < limit {
        result.extend(known.by_ref().take(2).map(|i| (i, false)));
        result.extend(explore.next().map(|i| (i, true)));
    }
    result.truncate(limit);
    result
}

#[test]
fn reserve_then_interleave() {
    let rows = vec![("a".into(), None); 6];
    assert_eq!(
        mix_order(rows, vec![5, 4], 5),
        [(0, false), (1, false), (5, true), (2, false), (4, true)]
    );
}
