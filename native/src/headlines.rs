use pyo3::prelude::*;
use std::collections::{HashMap, HashSet};

#[pyfunction]
pub fn estimate_tokens(text: &str) -> usize {
    let ascii = text.bytes().filter(u8::is_ascii).count();
    ascii.div_ceil(3) + (text.chars().count() - ascii) * 4 / 3
}

// Only accepted stories enter the postings, preserving first-match priority.
#[pyclass]
pub struct HeadlineIndex {
    stop: HashSet<String>,
    urls: HashSet<String>,
    lengths: Vec<usize>,
    postings: HashMap<String, Vec<usize>>,
}

#[pymethods]
impl HeadlineIndex {
    #[new]
    fn new(stop: HashSet<String>) -> Self {
        Self {
            stop,
            urls: HashSet::new(),
            lengths: Vec::new(),
            postings: HashMap::new(),
        }
    }
    fn insert(&mut self, url: &str, title: &str) -> bool {
        if self.urls.contains(url) {
            return false;
        }
        let lower = title.to_lowercase();
        let mut words: HashSet<_> = lower
            .split(|c: char| !c.is_ascii_alphanumeric())
            .filter(|s| s.len() >= 2 && !self.stop.contains(*s))
            .map(str::to_owned)
            .collect();
        let mut previous = None;
        for c in title
            .chars()
            .filter(|c| ('\u{3400}'..='\u{9fff}').contains(c))
        {
            if let Some(p) = previous {
                words.insert(format!("{p}{c}"));
            }
            previous = Some(c);
        }
        if words.len() >= 5 {
            let mut counts = HashMap::new();
            for word in &words {
                if let Some(matches) = self.postings.get(word) {
                    for &idx in matches {
                        let count = counts.entry(idx).or_insert(0usize);
                        *count += 1;
                        if *count >= 5 && *count * 100 >= 82 * words.len().min(self.lengths[idx]) {
                            return false;
                        }
                    }
                }
            }
            let id = self.lengths.len();
            self.lengths.push(words.len());
            for word in words {
                self.postings.entry(word).or_default().push(id);
            }
        }
        self.urls.insert(url.to_owned());
        true
    }
}

#[test]
fn rejected_titles_do_not_reserve_urls() {
    let mut index = HeadlineIndex::new(HashSet::new());
    assert!(index.insert("a", "one two three four five"));
    assert!(!index.insert("b", "ONE two three four five six"));
    assert!(index.insert("b", "other"));
    assert!(!index.insert("b", "another"));
}
