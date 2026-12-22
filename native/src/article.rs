use pyo3::prelude::*;

#[pyfunction]
pub fn clip_utf8(text: &str, limit: isize) -> &str {
    let mut end = if limit < 0 {
        text.len().saturating_add_signed(limit)
    } else {
        text.len().min(limit as usize)
    };
    while !text.is_char_boundary(end) {
        end -= 1;
    }
    &text[..end]
}

#[pyfunction]
pub fn article_body(text: &str) -> String {
    // Match str.splitlines and str.strip including Python's C0 separators.
    let mut result = String::new();
    let mut remaining = 12000;
    for raw in text.split([
        '\n', '\r', '\x0b', '\x0c', '\x1c', '\x1d', '\x1e', '\u{85}', '\u{2028}', '\u{2029}',
    ]) {
        let line = raw.trim_matches(|c: char| c.is_whitespace() || c == '\x1f');
        if line.chars().count() <= 25 {
            continue;
        }
        if !result.is_empty() {
            result.push('\n');
            remaining -= 1;
        }
        for c in line.chars().take(remaining) {
            result.push(c);
            remaining -= 1;
        }
        if remaining == 0 {
            break;
        }
    }
    result
}

#[pyfunction]
pub fn split_article(body: &str) -> (&str, &str) {
    let middle = body.chars().count() / 2;
    let mut split = 0;
    let mut fallback = 0;
    for (i, (offset, c)) in body.char_indices().enumerate().take(middle + 1) {
        if i == middle {
            fallback = offset;
        }
        if i >= middle / 2
            && (c == '。'
                || c == '\n'
                || (c == '.' && i < middle && body[offset..].starts_with(". ")))
        {
            split = offset + c.len_utf8();
        }
    }
    body.split_at(if split > 0 { split } else { fallback })
}

#[test]
fn preserve_utf8() {
    assert_eq!(clip_utf8("a😀", 4), "a");
    assert_eq!(split_article("一二。四五六"), ("一二。", "四五六"));
}
