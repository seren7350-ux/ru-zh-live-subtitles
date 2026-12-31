//! Compile only the native host for the target being built.
use std::{env, path::PathBuf, process::Command};
fn main() {
    match env::var("CARGO_CFG_TARGET_OS").as_deref() {
        Ok("macos") => macos(),
        Ok("windows") => windows(),
        _ => {}
    }
}

fn macos() {
    println!("cargo:rerun-if-changed=native/macos");
    println!("cargo:rerun-if-env-changed=RU_ZH_TEST_HOST");
    println!("cargo:rerun-if-env-changed=MACOSX_DEPLOYMENT_TARGET");
    // A non-Apple host can run cargo check without an SDK. Actual builds and
    // tests are linked by Xcode on macOS.
    if !cfg!(target_os = "macos") {
        return;
    }
    let out = PathBuf::from(env::var_os("OUT_DIR").unwrap());
    let arch = match env::var("CARGO_CFG_TARGET_ARCH").as_deref() {
        Ok("aarch64") => "arm64",
        Ok("x86_64") => "x86_64",
        _ => panic!("Unsupported macOS architecture"),
    };
    for source in ["host", "canvas"] {
        let object = out.join(format!("{source}.o"));
        let mut clang = Command::new("xcrun");
        let test_host = env::var("PROFILE").as_deref() == Ok("debug")
            && env::var_os("RU_ZH_TEST_HOST").is_some();
        let status = clang
            .args([
                "--sdk",
                "macosx",
                "clang",
                "-std=gnu17",
                "-fobjc-arc",
                "-fblocks",
                "-Wall",
                "-Werror=implicit-function-declaration",
                "-O2",
                "-arch",
                arch,
                "-c",
            ])
            .args(test_host.then_some("-DRZ_UI_TEST=1"))
            .arg(format!("native/macos/{source}.m"))
            .arg("-o")
            .arg(&object)
            .status()
            .expect("Xcode command line tools");
        assert!(status.success(), "Failed to build {source}.m");
        println!("cargo:rustc-link-arg={}", object.display());
    }
    for system in [
        "AppKit",
        "CoreGraphics",
        "CoreText",
        "AVFoundation",
        "QuartzCore",
    ] {
        println!("cargo:rustc-link-lib=framework={system}");
    }
    println!("cargo:rustc-link-lib=objc");
}

fn windows() {
    println!("cargo:rerun-if-changed=native/subtitles.ico");
    println!("cargo:rerun-if-changed=native/app.rc");
    let root = PathBuf::from(env::var_os("ProgramFiles(x86)").unwrap()).join("Windows Kits/10/bin");
    let rc = std::fs::read_dir(root)
        .ok()
        .into_iter()
        .flatten()
        .flatten()
        .map(|d| d.path().join("x64/rc.exe"))
        .filter(|p| p.is_file())
        .max()
        .unwrap_or_else(|| "rc.exe".into());
    let output = PathBuf::from(env::var_os("OUT_DIR").unwrap()).join("app.res");
    let status = Command::new(rc)
        .current_dir("native")
        .args(["/nologo", "/fo"])
        .arg(&output)
        .arg("app.rc")
        .status()
        .expect("Windows SDK resource compiler");
    assert!(status.success(), "Could not compile application resources");
    println!(
        "cargo:rustc-link-arg-bin=ru-zh-subtitles={}",
        output.display()
    );
}
