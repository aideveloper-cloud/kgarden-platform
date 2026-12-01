use anyhow::{bail, Context, Result};
use reqwest::blocking::{Client, RequestBuilder};
use reqwest::redirect::Policy;
use serde_json::{json, Value};
use std::cell::RefCell;
use std::collections::HashMap;
use std::time::Duration;

use crate::erpnext::truncate;

/// OpenBoxes REST client. Signs in with /api/login (a session cookie) as the bridge's service account,
/// which must be listed in OpenBoxes' KG_LOCAL_LOGIN_USERS while Keycloak sign-in is on.
pub struct Ob {
    http: Client,
    base: String,
    user: String,
    password: String,
    signed_in: RefCell<bool>,
    cache: RefCell<HashMap<String, Value>>,
}

impl Ob {
    pub fn new(base: &str, user: &str, password: &str) -> Result<Self> {
        Ok(Self {
            http: Client::builder()
                .cookie_store(true)
                .redirect(Policy::none())
                .timeout(Duration::from_secs(60))
                .build()?,
            base: base.to_string(),
            user: user.to_string(),
            password: password.to_string(),
            signed_in: RefCell::new(false),
            cache: RefCell::new(HashMap::new()),
        })
    }

    fn login(&self) -> Result<()> {
        let resp = self
            .http
            .post(format!("{}/api/login", self.base))
            .json(&json!({ "username": self.user, "password": self.password }))
            .send()?;
        if resp.status().as_u16() != 200 {
            bail!("OpenBoxes refused the bridge's sign-in ({}) - is {} in KG_LOCAL_LOGIN_USERS?", resp.status().as_u16(), self.user);
        }
        *self.signed_in.borrow_mut() = true;
        Ok(())
    }

    /// Sends a request, signing in first and once more if the session ran out.
    fn send(&self, build: impl Fn() -> RequestBuilder) -> Result<Value> {
        if !*self.signed_in.borrow() {
            self.login()?;
        }
        for attempt in 0..2 {
            let resp = build().header("Accept", "application/json").send()?;
            let status = resp.status().as_u16();
            let to_login = resp
                .headers()
                .get("location")
                .and_then(|l| l.to_str().ok())
                .is_some_and(|l| l.contains("/auth/login"));
            if (status == 401 || to_login) && attempt == 0 {
                self.login()?;
                continue;
            }
            let text = resp.text()?;
            if !(200..300).contains(&status) {
                bail!("OpenBoxes {status}: {}", ob_error(&text));
            }
            if text.trim().is_empty() {
                return Ok(Value::Null); // status changes answer 200 with no body
            }
            // a few calls (chooseLocation) answer a success in plain text
            return Ok(serde_json::from_str(&text).unwrap_or(Value::String(text)));
        }
        bail!("OpenBoxes keeps refusing the bridge's session")
    }

    pub fn get(&self, path: &str) -> Result<Value> {
        let url = format!("{}{}", self.base, path);
        self.send(|| self.http.get(&url))
    }

    pub fn post(&self, path: &str, body: &Value) -> Result<Value> {
        let url = format!("{}{}", self.base, path);
        self.send(|| self.http.post(&url).json(body))
    }

    pub fn put(&self, path: &str) -> Result<Value> {
        let url = format!("{}{}", self.base, path);
        self.send(|| self.http.put(&url))
    }

    /// One object of the generic API (/api/generic/<resource>/<id>), cached for the bridge's lifetime.
    /// Only for things that do not change (transaction entries, lots, inventories, locations).
    pub fn generic_cached(&self, resource: &str, id: &str) -> Result<Value> {
        let key = format!("{resource}/{id}");
        if let Some(v) = self.cache.borrow().get(&key) {
            return Ok(v.clone());
        }
        let v = self.get(&format!("/api/generic/{resource}/{id}"))?["data"].clone();
        if v.is_null() {
            bail!("OpenBoxes has no {resource} {id}");
        }
        self.cache.borrow_mut().insert(key, v.clone());
        Ok(v)
    }

    /// Exact match on one property (generic search; OpenBoxes 0.9 supports eq / like / ilike).
    pub fn search(&self, resource: &str, property: &str, value: &str) -> Result<Vec<Value>> {
        let body = json!({ "searchAttributes": [{ "property": property, "operator": "eq", "value": value }] });
        Ok(self.post(&format!("/api/generic/{resource}/search"), &body)?["data"].as_array().cloned().unwrap_or_default())
    }
}

fn ob_error(text: &str) -> String {
    if let Ok(v) = serde_json::from_str::<Value>(text) {
        if let Some(m) = v["errorMessage"].as_str() {
            return truncate(m, 400);
        }
    }
    truncate(text, 200)
}
