//! Round-robin candidate sampling, feedback scoring and model input budgets.
use crate::headlines::estimate_tokens;
use pyo3::prelude::*;
use std::collections::{BTreeMap, HashMap, VecDeque};

type Story = (u64, String, String, String, f64); // id, source bucket, publisher, topic, timestamp
type Stats = HashMap<String, HashMap<String, f64>>;
fn affinity(row: Option<&HashMap<String, f64>>, cycle: f64, recent: usize) -> f64 {
    let count = |name: &str| row.and_then(|r| r.get(name)).copied().unwrap_or_default();
    let exposure = 1. + count("shown");
    let positive = 8. * count("pinned") + 4. * count("opened") + count("browsed").min(8.);
    let negative = 4. * count("deleted");
    let preference = ((positive - negative) / (10. + positive + negative)).clamp(-0.5, 0.6);
    3. / exposure.sqrt() + ((2. + cycle).ln() / exposure).sqrt() + preference - 0.15 * recent as f64
}
#[pyfunction]
pub fn explore_pool(
    stories: Vec<Story>,
    stats: Stats,
    recent: Vec<String>,
    cycle: usize,
    limit: usize,
    percent: usize,
    now: f64,
) -> (Vec<usize>, Vec<u64>) {
    // Input is already newest first and excludes delivered headlines.
    let mut groups: BTreeMap<&str, VecDeque<usize>> = BTreeMap::new();
    for (i, story) in stories.iter().enumerate() {
        groups.entry(&story.1).or_default().push_back(i);
    }
    let mut groups: VecDeque<_> = groups.into_values().collect();
    if !groups.is_empty() {
        let n = cycle % groups.len();
        groups.rotate_left(n);
    }
    let mut pool = vec![];
    while pool.len() < 128.max(limit.saturating_mul(3)) {
        let Some(mut q) = groups.pop_front() else {
            break;
        };
        if let Some(i) = q.pop_front() {
            pool.push(i)
        }
        if !q.is_empty() {
            groups.push_back(q)
        }
    }
    let quota = limit
        .saturating_mul(percent)
        .div_ceil(100)
        .max(1)
        .min(pool.len());
    let mut candidates: Vec<_> = pool
        .iter()
        .map(|&i| {
            let story = &stories[i];
            let count = recent
                .iter()
                .rev()
                .take(24)
                .filter(|s| **s == story.3)
                .count();
            (story, affinity(stats.get(&story.3), cycle as f64, count))
        })
        .collect();
    let mut topics = HashMap::new();
    let mut publishers = HashMap::new();
    let mut reserved = Vec::with_capacity(quota);
    while reserved.len() < quota {
        let score = |(s, base): &(&Story, f64)| {
            let a = topics.get(&s.3).copied().unwrap_or(0);
            let b = publishers.get(&s.2).copied().unwrap_or(0);
            base - 2. * a as f64 - 0.6 * b as f64 + 0.3 * (1. - (now - s.4) / 172800.).max(0.)
        };
        let mut best = 0;
        for i in 1..candidates.len() {
            let rank = |j: usize| {
                (
                    score(&candidates[j]),
                    candidates[j].0 .4,
                    std::cmp::Reverse(candidates[j].0 .0),
                )
            };
            if rank(i) > rank(best) {
                best = i;
            }
        }
        let item = candidates.remove(best).0;
        *topics.entry(&item.3).or_insert(0) += 1;
        *publishers.entry(&item.2).or_insert(0) += 1;
        reserved.push(item.0);
    }
    (pool, reserved)
}

#[pyfunction]
pub fn compact_preferences(skill: &str, start: &str, end: &str, budget: i64) -> String {
    let (manual, learned) = skill.split_once(start).unwrap_or((skill, ""));
    let manual = manual
        .strip_prefix("---")
        .and_then(|s| s.split_once("---"))
        .map_or(manual, |(_, s)| s.trim_start());
    let learned = learned.split_once(end).map_or(learned, |(s, _)| s);
    let mut result = vec![];
    for (section, mut left) in [(manual, budget / 2), (learned, budget - budget / 2)] {
        for line in section.split([
            '\r', '\n', '\x0b', '\x0c', '\x1c', '\x1d', '\x1e', '\u{85}', '\u{2028}', '\u{2029}',
        ]) {
            if line.trim().is_empty()
                || ["#", "版本 ", "面向本人私人阅读", "尚未积累反馈"]
                    .iter()
                    .any(|p| line.starts_with(p))
            {
                continue;
            }
            let line = line.trim_matches([' ', '-']);
            let cost = estimate_tokens(line) as i64;
            if cost <= left {
                result.push(line);
                left -= cost + 1
            }
        }
    }
    result.join("\n")
}
#[pyfunction]
pub fn batch_budget(
    window: i64,
    system: &str,
    content: &str,
    count: i64,
    limit: i64,
    learning: bool,
    selecting: bool,
) -> (bool, i64) {
    let output = if selecting {
        192 + 6 * limit.min(count)
    } else if learning {
        768
    } else {
        192 + 128 * count
    };
    let mut budget = window - 128 - output;
    if selecting {
        budget = budget.min(3072).min(window * 3 / 4)
    }
    (
        (estimate_tokens(system) + estimate_tokens(content)) as i64 <= budget,
        output,
    )
}
#[test]
fn rank_samples_sources() {
    let stories = (1..=8)
        .map(|i| (i, (i % 2).to_string(), "A".into(), "AI".into(), 3.))
        .collect();
    let (pool, ids) = explore_pool(stories, HashMap::new(), vec![], 1, 8, 30, 4.);
    assert_eq!(pool, vec![0, 1, 2, 3, 4, 5, 6, 7]);
    assert_eq!(ids, vec![1, 2, 3]);
}
#[test]
fn budget_preserves_output() {
    assert_eq!(batch_budget(4096, "", "", 30, 10, false, true), (true, 252));
    assert!(!batch_budget(4096, "", &"中".repeat(3000), 30, 10, false, true).0);
}
