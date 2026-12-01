use anyhow::{bail, Context, Result};
use reqwest::blocking::{Client, RequestBuilder, Response};
use reqwest::Url;
use serde_json::{json, Value};
use std::time::Duration;

/// ERPNext REST client, signed in with the bridge's API key (integration account).
pub struct Erp {
    http: Client,
    base: Url,
    auth: String,
}

impl Erp {
    pub fn new(url: &str, key: &str, secret: &str) -> Result<Self> {
        Ok(Self {
            http: Client::builder().timeout(Duration::from_secs(60)).build()?,
            base: Url::parse(url).context("ERPNEXT_URL")?,
            auth: format!("token {key}:{secret}"),
        })
    }

    fn url(&self, segments: &[&str]) -> Url {
        let mut u = self.base.clone();
        u.path_segments_mut().expect("base URL").pop_if_empty().extend(segments);
        u
    }

    fn send(&self, req: RequestBuilder) -> Result<Value> {
        let resp: Response = req.header("Authorization", &self.auth).header("Accept", "application/json").send()?;
        let status = resp.status();
        let text = resp.text()?;
        if !status.is_success() {
            bail!("ERPNext {}: {}", status.as_u16(), server_error(&text));
        }
        serde_json::from_str(&text).with_context(|| format!("ERPNext answer is not JSON: {}", truncate(&text, 200)))
    }

    pub fn list(&self, doctype: &str, fields: &[&str], filters: Value, order_by: &str, start: usize, limit: usize) -> Result<Vec<Value>> {
        let req = self.http.get(self.url(&["api", "resource", doctype])).query(&[
            ("fields", json!(fields).to_string()),
            ("filters", filters.to_string()),
            ("order_by", order_by.to_string()),
            ("limit_start", start.to_string()),
            ("limit_page_length", limit.to_string()),
        ]);
        Ok(self.send(req)?["data"].as_array().cloned().unwrap_or_default())
    }

    pub fn get(&self, doctype: &str, name: &str) -> Result<Option<Value>> {
        let resp = self
            .http
            .get(self.url(&["api", "resource", doctype, name]))
            .header("Authorization", &self.auth)
            .header("Accept", "application/json")
            .send()?;
        if resp.status().as_u16() == 404 {
            return Ok(None);
        }
        let status = resp.status();
        let text = resp.text()?;
        if !status.is_success() {
            bail!("ERPNext {}: {}", status.as_u16(), server_error(&text));
        }
        Ok(Some(serde_json::from_str::<Value>(&text)?["data"].clone()))
    }

    pub fn insert(&self, doctype: &str, doc: &Value) -> Result<Value> {
        let req = self.http.post(self.url(&["api", "resource", doctype])).json(doc);
        Ok(self.send(req)?["data"].clone())
    }

    /// A whitelisted method (POST /api/method/<path>); returns its "message".
    pub fn call(&self, method: &str, args: &Value) -> Result<Value> {
        let req = self.http.post(self.url(&["api", "method", method])).json(args);
        Ok(self.send(req)?["message"].clone())
    }

    /// Submit a draft that a previous, interrupted run left behind.
    pub fn submit(&self, doctype: &str, name: &str) -> Result<Value> {
        let doc = self.get(doctype, name)?.with_context(|| format!("{doctype} {name} is gone"))?;
        let req = self
            .http
            .post(self.url(&["api", "method", "frappe.client.submit"]))
            .json(&json!({ "doc": doc }));
        Ok(self.send(req)?["message"].clone())
    }
}

/// The useful part of a Frappe error answer (exception or server messages), never the whole traceback.
fn server_error(text: &str) -> String {
    if let Ok(v) = serde_json::from_str::<Value>(text) {
        if let Some(msgs) = v["_server_messages"].as_str() {
            if let Ok(list) = serde_json::from_str::<Vec<String>>(msgs) {
                let parts: Vec<String> = list
                    .iter()
                    .map(|m| serde_json::from_str::<Value>(m).ok().and_then(|x| x["message"].as_str().map(String::from)).unwrap_or_else(|| m.clone()))
                    .collect();
                return truncate(&strip_tags(&parts.join(" | ")), 400);
            }
        }
        if let Some(e) = v["exception"].as_str() {
            return truncate(e, 400);
        }
    }
    truncate(text, 300)
}

fn strip_tags(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut inside = false;
    for c in s.chars() {
        match c {
            '<' => inside = true,
            '>' => inside = false,
            _ if !inside => out.push(c),
            _ => {}
        }
    }
    out
}

pub fn truncate(s: &str, n: usize) -> String {
    if s.chars().count() <= n {
        s.to_string()
    } else {
        s.chars().take(n).collect::<String>() + "…"
    }
}
