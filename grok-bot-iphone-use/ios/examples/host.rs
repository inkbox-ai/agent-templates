//! Local test: run the server on the Mac against a reachable WDA (no tunnel).
//! usage: host <phonebridge.json>   (set wda_url / mjpeg_addr in the json)
fn main() {
    let p = std::env::args().nth(1).expect("config path");
    let cfg = inkbox_ios_tunnel::Config::load(std::path::Path::new(&p)).expect("config");
    let tunnel = std::env::var("PB_TUNNEL").is_ok();
    inkbox_ios_tunnel::run(cfg, tunnel);
}
