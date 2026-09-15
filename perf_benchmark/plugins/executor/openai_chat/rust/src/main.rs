mod decoder;
fn main() {
    perf_rustprocess::run(decoder::create);
}
