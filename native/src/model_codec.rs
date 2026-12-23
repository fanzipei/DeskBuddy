//! OpenAI chat codec. Credentials belong only to the HTTP transport.
use pyo3::{exceptions::PyValueError, prelude::*};
use serde_json::{json, Value};

#[pyfunction]
pub fn text_payload(
    model: &str,
    system: &str,
    content: &str,
    disable_thinking: bool,
    output: Option<u32>,
) -> String {
    let mut payload = json!({
        "model": model,
        "messages": [{"role":"system", "content":system}, {"role":"user", "content":content}],
        "stream": false
    });
    if let Some(limit) = output {
        payload["max_tokens"] = json!(limit);
        if disable_thinking {
            payload["chat_template_kwargs"] = json!({"enable_thinking":false});
        }
    }
    payload.to_string()
}

fn decode(raw: &[u8], news: bool) -> Result<Option<String>, &'static str> {
    const FORMAT: &str = "API 返回格式不兼容。";
    let value: Value = serde_json::from_slice(raw).map_err(|_| FORMAT)?;
    let choice = &value["choices"][0];
    if choice["finish_reason"] == "length" {
        return Ok(None);
    }
    let mut text = choice["message"]
        .get("content")
        .ok_or(FORMAT)?
        .as_str()
        .unwrap_or_default()
        .trim();
    if news && text.starts_with("<think>") {
        text = text
            .split_once("</think>")
            .map_or("", |(_, body)| body.trim());
    }
    if text.is_empty() {
        return Err("模型未返回文字。");
    }
    Ok(Some(text.to_owned()))
}

#[pyfunction]
pub fn chat_reply(raw: &[u8], news: bool) -> PyResult<Option<String>> {
    decode(raw, news).map_err(PyValueError::new_err)
}

#[test]
fn partial_output_is_not_a_reply() {
    assert_eq!(
        decode(br#"{"choices":[{"finish_reason":"length"}]}"#, true),
        Ok(None)
    );
    assert!(decode(br#"{"choices":[]}"#, true).is_err());
    let raw = br#"{"choices":[{"message":{"content":"<think>notes</think> answer"}}]}"#;
    assert_eq!(decode(raw, true).unwrap().unwrap(), "answer");
    assert_eq!(
        decode(raw, false).unwrap().unwrap(),
        "<think>notes</think> answer"
    );
}

#[test]
fn standard_requests_have_no_private_options() {
    let standard = text_payload("test", "select", "titles", false, Some(128));
    assert!(!standard.contains("chat_template_kwargs"));
    assert!(text_payload("test", "select", "titles", true, Some(128)).contains("enable_thinking"));
}
