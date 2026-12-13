//! Local HTTP server the tunnel forwards to. Only listens on 127.0.0.1.
//!
//! Auth:
//!   /mcp                 control token: `Authorization: Bearer <control>` or path `/t/<control>/mcp`
//!   /live, /live/frame, /live/events   `?k=<view or control>`
//!   /debug/log           `?k=<control>`
//!   /debug/trace         `?k=<control>[&since=<unix seconds>]` touches with coordinates and timing
//!   /healthz             open (no details)
use std::convert::Infallible;
use std::sync::Arc;
use std::time::Duration;

use bytes::Bytes;
use http_body_util::{BodyExt, Full, Limited};
use hyper::body::Incoming;
use hyper::{Request, Response, StatusCode};
use serde_json::{json, Value};

use crate::{live, mcp, State};

type Resp = Response<Full<Bytes>>;

fn resp(code: StatusCode, ctype: &str, body: impl Into<Bytes>) -> Resp {
    Response::builder()
        .status(code)
        .header("content-type", ctype)
        .header("cache-control", "no-store")
        .header("referrer-policy", "no-referrer")
        .body(Full::new(body.into()))
        .unwrap()
}

fn jresp(code: StatusCode, v: &Value) -> Resp {
    resp(code, "application/json", serde_json::to_vec(v).unwrap())
}

fn ct_eq(a: &str, b: &str) -> bool {
    if a.is_empty() || a.len() != b.len() {
        return false;
    }
    a.bytes().zip(b.bytes()).fold(0u8, |acc, (x, y)| acc | (x ^ y)) == 0
}

fn query(q: &str, key: &str) -> String {
    q.split('&')
        .filter_map(|kv| kv.split_once('='))
        .find(|(k, _)| *k == key)
        .map(|(_, v)| v.to_string())
        .unwrap_or_default()
}

fn unauthorized() -> Resp {
    let mut r = jresp(StatusCode::UNAUTHORIZED, &json!({"error": "unauthorized"}));
    r.headers_mut().insert("www-authenticate", "Bearer".parse().unwrap());
    r
}

async fn handle(req: Request<Incoming>, st: Arc<State>) -> Result<Resp, Infallible> {
    let mut path = req.uri().path().to_string();
    let q = req.uri().query().unwrap_or("").to_string();
    let mut control_ok = false;

    if let Some(rest) = path.strip_prefix("/t/") {
        let (tok, tail) = rest.split_once('/').unwrap_or((rest, ""));
        if !ct_eq(tok, &st.cfg.control) {
            return Ok(unauthorized());
        }
        control_ok = true;
        path = format!("/{tail}");
    }

    let k = query(&q, "k");
    let viewer_ok = ct_eq(&k, &st.cfg.view) || ct_eq(&k, &st.cfg.control);

    match path.as_str() {
        "/healthz" => Ok(jresp(StatusCode::OK, &json!({"ok": true}))),

        "/mcp" | "/mcp/" => {
            let bearer = req
                .headers()
                .get("authorization")
                .and_then(|v| v.to_str().ok())
                .and_then(|v| v.strip_prefix("Bearer ").or_else(|| v.strip_prefix("bearer ")))
                .unwrap_or("")
                .trim()
                .to_string();
            if !(control_ok || ct_eq(&bearer, &st.cfg.control)) {
                return Ok(unauthorized());
            }
            if req.method() != hyper::Method::POST {
                return Ok(resp(StatusCode::METHOD_NOT_ALLOWED, "text/plain", "POST only (stateless MCP)"));
            }
            let body = match Limited::new(req.into_body(), 4 << 20).collect().await {
                Ok(b) => b.to_bytes(),
                Err(_) => return Ok(resp(StatusCode::PAYLOAD_TOO_LARGE, "text/plain", "too large")),
            };
            let msg: Value = match serde_json::from_slice(&body) {
                Ok(v) => v,
                Err(_) => {
                    return Ok(jresp(StatusCode::BAD_REQUEST,
                        &json!({"jsonrpc": "2.0", "id": null, "error": {"code": -32700, "message": "parse error"}})))
                }
            };
            let out = if let Value::Array(items) = &msg {
                let mut rs = Vec::new();
                for m in items {
                    if let Some(r) = mcp::handle(&st, m).await {
                        rs.push(r);
                    }
                }
                if rs.is_empty() { None } else { Some(Value::Array(rs)) }
            } else {
                mcp::handle(&st, &msg).await
            };
            Ok(match out {
                Some(v) => jresp(StatusCode::OK, &v),
                None => resp(StatusCode::ACCEPTED, "application/json", ""),
            })
        }

        "/live" if viewer_ok => Ok(resp(StatusCode::OK, "text/html; charset=utf-8", live::HTML)),
        "/live/frame" if viewer_ok => {
            let after: u64 = query(&q, "after").parse().unwrap_or(0);
            Ok(match st.live.frame_after(after, Duration::from_secs(4)).await {
                Some((seq, jpg)) => {
                    let mut r = resp(StatusCode::OK, "image/jpeg", jpg);
                    r.headers_mut().insert("x-seq", seq.to_string().parse().unwrap());
                    r
                }
                None => resp(StatusCode::NO_CONTENT, "image/jpeg", ""),
            })
        }
        "/live/events" if viewer_ok => {
            let since: u64 = query(&q, "since").parse().unwrap_or(0);
            let mut v = st.live.events_since(since);
            v["tunnel"] = json!(st.tunnel_status.lock().unwrap().clone());
            v["revoked"] = json!(st.wda.revoked.load(std::sync::atomic::Ordering::SeqCst));
            Ok(jresp(StatusCode::OK, &v))
        }
        "/live" | "/live/frame" | "/live/events" => Ok(unauthorized()),

        "/debug/trace" if ct_eq(&k, &st.cfg.control) || control_ok => {
            let since = query(req.uri().query().unwrap_or(""), "since").parse::<f64>().unwrap_or(0.0);
            Ok(jresp(StatusCode::OK, &crate::trace::dump(since)))
        }

        "/debug/log" if ct_eq(&k, &st.cfg.control) || control_ok => {
            Ok(resp(StatusCode::OK, "text/plain; charset=utf-8", crate::log_text()))
        }

        _ => Ok(resp(StatusCode::NOT_FOUND, "text/plain", "not found")),
    }
}

pub async fn serve(st: Arc<State>) -> anyhow::Result<()> {
    let listener = tokio::net::TcpListener::bind(("127.0.0.1", st.cfg.port)).await?;
    crate::log(format!("http listening on 127.0.0.1:{}", st.cfg.port));
    loop {
        let (sock, _) = listener.accept().await?;
        let st = st.clone();
        tokio::spawn(async move {
            let svc = hyper::service::service_fn(move |req| handle(req, st.clone()));
            let _ = hyper::server::conn::http1::Builder::new()
                .serve_connection(hyper_util::rt::TokioIo::new(sock), svc)
                .await;
        });
    }
}
