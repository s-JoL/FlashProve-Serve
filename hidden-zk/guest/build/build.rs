use sp1_build::{build_program_with_args, BuildArgs};

/// FL2HZ_REMAP holds `real=public` pairs of paths with colons between them.
fn main() {
    println!("cargo:rerun-if-env-changed=FL2HZ_REMAP");
    let pairs = std::env::var("FL2HZ_REMAP").expect("run hidden-zk/guest/build.sh");
    let rustflags = pairs.split(':').map(|pair| format!("--remap-path-prefix={pair}")).collect();
    build_program_with_args("..", BuildArgs { locked: true, rustflags, ..Default::default() });
}
