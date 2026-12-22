use pyo3::prelude::*;
use std::collections::HashMap;

type Operation = (String, String, Option<String>);

// Positions address the concatenation of confirmed rows and queued operations.
// Replacing an existing ID keeps its insertion position, like a Python dict.
#[pyfunction]
pub fn panel_order(
    ids: Vec<String>,
    ops: Vec<Operation>,
    created: Vec<f64>,
    order: Vec<String>,
) -> PyResult<Vec<usize>> {
    let base = ids.len();
    if base + ops.len() != created.len() {
        return Err(pyo3::exceptions::PyValueError::new_err(
            "Missing timestamps",
        ));
    }
    let mut active = HashMap::new();
    for (i, id) in ids.into_iter().enumerate() {
        active.entry(id).or_insert((i, i)).1 = i;
    }
    for (i, (op, id, old)) in ops.into_iter().enumerate() {
        let pos = base + i;
        if op == "edit" {
            if let Some(old) = old {
                active.remove(&old);
            }
        }
        match op.as_str() {
            "add" | "edit" => active.entry(id).or_insert((pos, pos)).1 = pos,
            "delete" => {
                active.remove(&id);
            }
            _ => (),
        }
    }
    let ordered: Vec<_> = order
        .iter()
        .filter_map(|id| active.get(id).map(|v| v.1))
        .collect();
    for id in order {
        active.remove(&id);
    }
    let mut new: Vec<_> = active.into_values().collect();
    new.sort_by(|a, b| created[b.1].total_cmp(&created[a.1]).then(a.0.cmp(&b.0)));
    Ok(new.into_iter().map(|v| v.1).chain(ordered).collect())
}

#[pyfunction]
pub fn retired_ids(id: String, ops: Vec<Operation>) -> Vec<String> {
    let mut versions = vec![id];
    for (op, key, original) in ops.into_iter().rev() {
        if op == "edit" && versions.last() == Some(&key) {
            if let Some(old) = original {
                versions.push(old);
            }
        }
    }
    versions
}

type Queued = (String, String, String, Option<String>);

// Return retained rows, whether to clear the last sent note, and the row
// replacing it. A duplicate acknowledgement never advances the queue.
#[pyfunction]
pub fn acknowledge(
    ops: Vec<Queued>,
    qid: &str,
    last: Option<&str>,
) -> (Vec<usize>, bool, Option<usize>) {
    let mut keep = Vec::new();
    let mut clear = false;
    let mut replacement = None;
    let mut handled = false;
    for (i, (key, action, id, original)) in ops.iter().enumerate() {
        if key != qid {
            keep.push(i);
            continue;
        }
        if handled {
            continue;
        }
        handled = true;
        match action.as_str() {
            "delete" if last == Some(id.as_str()) => clear = true,
            "add" => replacement = Some(i),
            "edit" if original.as_deref() == last => replacement = Some(i),
            _ => (),
        }
    }
    (keep, clear, replacement)
}

#[test]
fn follow_only_matching_chain() {
    let edit = |a: &str, b: &str| ("edit".into(), b.to_owned(), Some(a.to_owned()));
    assert_eq!(
        retired_ids(
            "c".into(),
            vec![edit("a", "b"), edit("x", "y"), edit("b", "c")]
        ),
        ["c", "b", "a"]
    );
}
