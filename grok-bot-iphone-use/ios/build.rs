fn main() {
    println!("cargo:rerun-if-changed=src/pb_notify.m");
    println!("cargo:rerun-if-changed=src/pb_ui.m");
    println!("cargo:rerun-if-changed=src/pb_keepalive.m");
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("ios") {
        cc::Build::new()
            .file("src/pb_notify.m")
            .file("src/pb_ui.m")
            .file("src/pb_keepalive.m")
            .flag("-fobjc-arc")
            .flag("-fmodules")
            .flag("-Wno-unused-parameter")
            .compile("pb_native");
        println!("cargo:rustc-link-lib=framework=UserNotifications");
        println!("cargo:rustc-link-lib=framework=AVFoundation");
        println!("cargo:rustc-link-lib=framework=CoreLocation");
    }
}
