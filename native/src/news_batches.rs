//! Plan, validate and merge bounded requests. The callback owns API credentials,
//! transport errors and the per-model window cache. No headlines are logged.
use crate::{
    article::split_article,
    headlines::estimate_tokens,
    recommend::{batch_budget, compact_preferences},
};
use pyo3::{exceptions::PyValueError, prelude::*};
use serde_json::{json, Value};
use std::collections::HashSet;

fn invalid(message: &str) -> PyErr {
    PyValueError::new_err(message.to_owned())
}

fn parse(text: &str) -> PyResult<Value> {
    let text = text.trim();
    let body = if text.starts_with("```") {
        text.split_once('\n')
            .map(|(_, rest)| rest.trim_end_matches('`'))
            .unwrap_or("")
    } else {
        text
    };
    serde_json::from_str(body).map_err(|_| invalid("模型未返回有效的新闻 JSON。"))
}

// The first attempt leaves room for reasoning; an output cap is not an
// input-window error. Grow only within the remaining window, never the input.
fn news_output_bounds(window: i64, system: &str, content: &str, minimum: i64) -> (i64, i64) {
    let used = (estimate_tokens(system) + estimate_tokens(content)) as i64;
    let available = (window - used - 128).max(0);
    (
        minimum.max(1024).min(available),
        minimum.max(3072).min(available),
    )
}

struct Model<'a, 'py> {
    system: &'a str,
    window: i64,
    request: &'a Bound<'py, PyAny>,
}

impl Model<'_, '_> {
    fn complete(&mut self, content: &str, minimum: i64, split: bool) -> PyResult<Option<String>> {
        let (first, retry) = news_output_bounds(self.window, self.system, content, minimum);
        let (reply, window): (Option<String>, i64) = self
            .request
            .call1((content, first, retry, split))?
            .extract()?;
        self.window = window;
        Ok(reply)
    }

    fn summarize(&mut self, mut payload: Value, depth: usize) -> PyResult<String> {
        let content = payload.to_string();
        if (estimate_tokens(self.system) + estimate_tokens(&content)) as i64 + 512 <= self.window {
            if let Some(reply) = self.complete(&content, 384, depth < 8)? {
                return Ok(reply);
            }
        }
        if depth >= 8 {
            return Err(invalid("正文分段次数已达上限，请检查模型窗口。"));
        }
        let body = payload["body"]
            .as_str()
            .ok_or_else(|| invalid("简讯缺少正文。"))?;
        let reports = payload["related_reports"]
            .as_array()
            .filter(|r| !r.is_empty());
        let mut parts = Vec::new();
        if let Some(reports) = reports {
            if !body.is_empty() {
                parts.push(body.to_owned());
            }
            for report in reports {
                parts.push(format!(
                    "{}\n{}",
                    report["title"].as_str().unwrap_or_default(),
                    report["text"].as_str().unwrap_or_default()
                ));
            }
        } else {
            if body.chars().count() < 256 {
                return Err(invalid("模型窗口不足以容纳简讯提示和最短正文。"));
            }
            let (left, right) = split_article(body);
            parts.extend([left.to_owned(), right.to_owned()]);
        }
        payload["related_reports"] = json!([]);
        let original: usize = parts.iter().map(|s| s.chars().count()).sum();
        let mut sections = Vec::new();
        for part in parts {
            payload["body"] = Value::String(part);
            sections.push(self.summarize(payload.clone(), depth + 1)?);
        }
        let combined = sections.join("\n");
        if combined.chars().count() >= original {
            return Err(invalid("分段简讯未能缩短正文，请检查模型窗口。"));
        }
        payload["body"] = Value::String(combined);
        self.summarize(payload, depth + 1)
    }
}

fn validate(value: &Value, ids: &HashSet<u64>, selecting: bool) -> PyResult<Vec<Value>> {
    let key = if selecting {
        "selected"
    } else {
        "translations"
    };
    let choices = value[key]
        .as_array()
        .ok_or_else(|| invalid("模型返回了无效的分批新闻列表。"))?;
    let mut seen = HashSet::new();
    let mut result = Vec::new();
    for item in choices {
        let id = item["id"]
            .as_u64()
            .or_else(|| if selecting { item.as_u64() } else { None });
        if let Some(id) = id.filter(|k| ids.contains(k)) {
            if seen.insert(id) {
                result.push(if selecting {
                    json!({"id": id})
                } else {
                    item.clone()
                });
            } else if !selecting {
                return Err(invalid("模型返回了重复的新闻编号。"));
            }
        } else if !selecting {
            return Err(invalid("模型返回了无效的分批新闻列表。"));
        }
    }
    if selecting && !choices.is_empty() && result.is_empty() {
        return Err(invalid("推荐结果中没有本批有效编号。"));
    }
    Ok(result)
}

fn interleave(groups: &[Vec<Value>], limit: usize) -> Vec<Value> {
    let ranks = groups.iter().map(Vec::len).max().unwrap_or(0);
    (0..ranks)
        .flat_map(|rank| groups.iter().filter_map(move |group| group.get(rank)))
        .take(limit)
        .cloned()
        .collect()
}

// A depth-first stack preserves source order. Learning updates the shared
// profile before the next chunk is prepared; translation keeps all rows.
#[pyfunction]
pub fn news_batches(
    system: &str,
    source: &str,
    markers: (&str, &str),
    limit: usize,
    window: i64,
    request: &Bound<'_, PyAny>,
) -> PyResult<(String, usize)> {
    let mut model = Model {
        system,
        window,
        request,
    };
    let mut base = parse(source)?;
    if !base.is_object() || window <= 0 {
        return Err(invalid("无效的新闻数据或模型窗口。"));
    }
    if base.get("body").is_some() {
        return Ok((model.summarize(base, 0)?, 0));
    }
    let learning = base.get("feedback").is_some();
    let selecting = base.get("exploration_ids").is_some();
    let translating = !learning && !selecting;
    let field = if learning { "feedback" } else { "headlines" };
    let mut rows = match base[field].take() {
        Value::Array(rows) => rows,
        _ => return Err(invalid("新闻数据缺少列表。")),
    };
    let (start, end) = markers;
    let skill = base["skill"].as_str().unwrap_or_default().to_owned();
    if learning {
        let manual = skill.split_once(start).map_or(skill.as_str(), |(s, _)| s);
        base["skill"] = Value::String(compact_preferences(manual, start, end, 768));
        for row in &mut rows {
            if let Some(obj) = row.as_object_mut() {
                obj.retain(|k, _| {
                    matches!(
                        k.as_str(),
                        "id" | "title" | "kind" | "topic" | "recommendation_lane"
                    )
                });
            }
        }
    }
    if selecting {
        base.as_object_mut().unwrap().remove("exploration_quota");
    }

    let mut stack = vec![rows.as_slice()];
    let mut ranked = Vec::new();
    while let Some(batch) = stack.pop() {
        let ids: HashSet<_> = batch.iter().filter_map(|row| row["id"].as_u64()).collect();
        let mut payload = base.clone();
        if selecting {
            payload["skill"] = Value::String(compact_preferences(
                &skill,
                start,
                end,
                (model.window / 8).min(512),
            ));
            if let Some(reserved) = payload["exploration_ids"].as_array_mut() {
                reserved.retain(|v| v.as_u64().is_some_and(|k| ids.contains(&k)));
            }
            payload[field] =
                Value::Array(batch.iter().map(|r| json!([r["id"], r["title"]])).collect());
        } else {
            payload[field] = Value::Array(batch.to_vec());
            if translating && batch.len() < rows.len() {
                payload.as_object_mut().unwrap().remove("previous_response");
            }
        }
        let content = payload.to_string();
        let (fits, minimum) = batch_budget(
            model.window,
            system,
            &content,
            batch.len() as i64,
            limit.min(rows.len()) as i64,
            learning,
            selecting,
        );
        let split = batch.len() > 1;
        let reply = if fits {
            model.complete(&content, minimum, split)?
        } else {
            None
        };
        let Some(reply) = reply else {
            if !split {
                return Err(invalid("单条新闻和提示超出当前模型可用窗口。"));
            }
            let (left, right) = batch.split_at(batch.len() / 2);
            stack.push(right);
            stack.push(left);
            continue;
        };
        if translating && batch.len() == rows.len() {
            // The caller checks title quality and can request a correction.
            return Ok((reply, 1));
        }
        let result = parse(&reply)?;
        if learning {
            if !result.as_object().is_some_and(|obj| {
                obj.len() == 3
                    && ["prefer", "avoid", "uncertain"]
                        .iter()
                        .all(|k| obj.contains_key(*k))
            }) {
                return Err(invalid("分批学习返回了无效的兴趣档案。"));
            }
            base["previous_profile"] = result;
        } else {
            ranked.push(validate(&result, &ids, selecting)?);
        }
    }
    let count = ranked.len();
    let result = if learning {
        base["previous_profile"].take()
    } else if selecting {
        json!({"selected": interleave(&ranked, limit)})
    } else {
        json!({"translations": ranked.into_iter().flatten().collect::<Vec<_>>()})
    };
    Ok((result.to_string(), count))
}

#[test]
fn output_respects_remaining_window() {
    assert_eq!(news_output_bounds(4096, "", "", 198), (1024, 3072));
    assert_eq!(news_output_bounds(1024, "", "中中中", 198), (892, 892));
}

#[test]
fn filter_ids_and_interleave() {
    let first = validate(
        &json!({"selected":[true,99,2,2,{"id":1}]}),
        &HashSet::from([1, 2]),
        true,
    )
    .unwrap();
    let second = vec![json!({"id":3})];
    assert_eq!(
        interleave(&[first, second], 2),
        vec![json!({"id":2}), json!({"id":3})]
    );
}
