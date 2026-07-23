#!/usr/bin/env bash
set -euo pipefail

project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$project_dir"

for command_name in docker gzip tar; do
    if ! command -v "$command_name" >/dev/null 2>&1; then
        echo "Required command is unavailable: $command_name" >&2
        exit 2
    fi
done

version="$(python3 -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')"
image_repository="${PERF_BENCHMARK_IMAGE_REPOSITORY:-perf-benchmark}"
helm_image="${PERF_BENCHMARK_HELM_IMAGE:-alpine/helm:3.18.4}"
pip_index_url="${PERF_BENCHMARK_PIP_INDEX_URL:-https://pypi.org/simple}"
mkdir -p dist

release_tmp="$(mktemp -d "$project_dir/.release-tmp.XXXXXX")"
case "$release_tmp" in
    "$project_dir"/.release-tmp.*) ;;
    *)
        echo "Unexpected temporary directory: $release_tmp" >&2
        exit 2
        ;;
esac
cleanup() {
    rm -rf -- "$release_tmp"
}
trap cleanup EXIT

run_helm() {
    if command -v helm >/dev/null 2>&1; then
        helm "$@"
        return
    fi
    docker run --rm \
        -v "$project_dir:/work" \
        -w /work \
        "$helm_image" "$@"
}

build_image() {
    local arch="$1"
    local platform="linux/$arch"
    local image_tag="$image_repository:$version-$arch"
    local archive="dist/perf-benchmark-$version-linux-$arch.tar.gz"
    local archive_tmp="$release_tmp/perf-benchmark-$version-linux-$arch.tar.gz"

    echo "Building $image_tag for $platform"
    docker build \
        --platform "$platform" \
        --build-arg "PIP_INDEX_URL=$pip_index_url" \
        --tag "$image_tag" \
        .

    local actual_os actual_arch
    actual_os="$(docker image inspect "$image_tag" --format '{{.Os}}')"
    actual_arch="$(docker image inspect "$image_tag" --format '{{.Architecture}}')"
    if [[ "$actual_os/$actual_arch" != "$platform" ]]; then
        echo "Image platform mismatch: expected $platform, got $actual_os/$actual_arch" >&2
        exit 3
    fi

    docker run --rm --platform "$platform" --entrypoint sh "$image_tag" -c \
        'test -f /app/repository/datasets/pg1184.txt \
        && test -f /app/repository/datasets/shakespeare.txt \
        && test -f /app/perf_benchmark/repository/tokenizer/index.json \
        && test -f /app/examples/README.md \
        && perf-benchmark --version'

    docker save "$image_tag" | gzip -1 > "$archive_tmp"
    gzip -t "$archive_tmp"
    mv "$archive_tmp" "$archive"
    echo "Created $archive"
}

package_chart() {
    local arch="$1"
    local stage_dir="$release_tmp/perf-benchmark-$arch"
    local stage_rel="${stage_dir#"$project_dir/"}"
    local package_dir="$release_tmp/helm-$arch"
    local package_rel="${package_dir#"$project_dir/"}"
    local packaged_chart="$package_dir/perf-benchmark-$version.tgz"
    local archive="dist/perf-benchmark-$version-linux-$arch.tgz"

    cp -R helm/perf-benchmark "$stage_dir"
    cp "helm/perf-benchmark/values-$arch.yaml" "$stage_dir/values.yaml"
    sed "s|^  repository: perf-benchmark$|  repository: $image_repository|" \
        "$stage_dir/values.yaml" > "$stage_dir/values.yaml.tmp"
    mv "$stage_dir/values.yaml.tmp" "$stage_dir/values.yaml"
    mkdir -p "$package_dir"

    run_helm lint "$stage_rel"
    run_helm package "$stage_rel" --destination "$package_rel"
    test -f "$packaged_chart"
    mv "$packaged_chart" "$archive"

    local rendered
    rendered="$(run_helm template "perf-benchmark-$arch" "$archive")"
    grep -q "image: \"$image_repository:$version-$arch\"" <<<"$rendered"
    grep -q "kubernetes.io/arch: $arch" <<<"$rendered"
    echo "Created $archive"
}

build_image amd64
build_image arm64
package_chart amd64
package_chart arm64

artifacts=(
    "dist/perf-benchmark-$version-linux-amd64.tar.gz"
    "dist/perf-benchmark-$version-linux-arm64.tar.gz"
    "dist/perf-benchmark-$version-linux-amd64.tgz"
    "dist/perf-benchmark-$version-linux-arm64.tgz"
)
checksum_file="dist/SHA256SUMS-$version.txt"
if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "${artifacts[@]}" > "$checksum_file"
else
    shasum -a 256 "${artifacts[@]}" > "$checksum_file"
fi

echo "Created $checksum_file"
