#!/usr/bin/env bash
# Builds the eight MPA-Corpus images from the Dockerfiles under deploy/, checks
# that each one is usable, and with --push publishes them.
# `.github/workflows/release.yml` runs it on a release tag; run by hand without
# --push it is the same build and the same checks, on the local Docker daemon.
#
#   scripts/release-images.sh build <tag> [--arch=amd64|arm64] [--push] [image …]
#   scripts/release-images.sh merge <tag> --digests=FILE [image …]
#
# The images: backend, gateway, pdf-plugin, image-plugin, office-plugin,
# plaintext-plugin, office-convert (the office plugin's helper) and postgres
# (the official image with pg_textsearch built in), each published as
# `$IMAGE_PREFIX/mpa-<image>`. Naming some builds only those, e.g.
# `scripts/release-images.sh build v0.0.0-try backend gateway`.
#
# `build` builds for the platform of the host. With --arch it tags
# `<tag>-<arch>`, which is what the release does on one runner per
# architecture; `merge` then joins those into one multi-arch `<tag>` (and
# `latest` for a release proper, `v1.2.3`: a pre-release `v1.2.3-rc.1` never
# moves `latest`) and writes `mpa-<image> sha256:<digest>` per image into the
# --digests file, as the registry now serves it. The release workflow writes
# those into the packaged chart (deploy/helm/mpa-corpus, `image.digests`), so
# the chart deploys exactly these builds even if a tag is moved later.
#
# IMAGE_PREFIX defaults to `ghcr.io/$GITHUB_REPOSITORY` in Actions and to
# `mpa-local` elsewhere, lowercased, since a registry refuses capitals.
# The gateway is built for the base path MPA_BASE_PATH (empty = the root) and
# with VITE_COMPARISON_ELSEWHERE (empty = the comparison of this instance);
# both are build arguments of deploy/Dockerfile.gateway.
#
# Nothing is pushed until every image has been built and checked, so a run
# whose fifth image fails publishes none of them rather than a set that does
# not fit together.
set -euo pipefail

cd "$(dirname "$0")/.."

ALL=(backend gateway pdf-plugin image-plugin office-plugin plaintext-plugin office-convert postgres)

usage() { sed -n '2,32p' "$0" | sed 's/^# \{0,1\}//'; }

mode=${1:-}
shift || true
case "$mode" in
    build | merge) ;;
    -h | --help | "") usage; exit 0 ;;
    *) echo "unknown mode $mode (build or merge)" >&2; exit 2 ;;
esac

tag=""
arch=""
push=false
digests_file=""
only=()
for arg in "$@"; do
    case "$arg" in
        --push) push=true ;;
        --arch=*) arch=${arg#--arch=} ;;
        --digests=*) digests_file=${arg#--digests=} ;;
        -*) echo "unknown option $arg" >&2; exit 2 ;;
        *) if [ -z "$tag" ]; then tag="$arg"; else only+=("$arg"); fi ;;
    esac
done
[ -n "$tag" ] || { usage >&2; exit 2; }
[[ $tag =~ ^v[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$ ]] ||
    { echo "the tag must read v1.2.3 or v1.2.3-rc.1, got '$tag'" >&2; exit 2; }
[ -z "$arch" ] || [[ $arch =~ ^(amd64|arm64)$ ]] || { echo "--arch is amd64 or arm64" >&2; exit 2; }

images=("${ALL[@]}")
if [ "${#only[@]}" -gt 0 ]; then
    for name in "${only[@]}"; do
        printf '%s\n' "${ALL[@]}" | grep -qx "$name" || { echo "no image called $name" >&2; exit 2; }
    done
    images=("${only[@]}")
fi

if [ -n "${GITHUB_REPOSITORY:-}" ]; then default_prefix="ghcr.io/$GITHUB_REPOSITORY"; else default_prefix="mpa-local"; fi
prefix=$(printf '%s' "${IMAGE_PREFIX:-$default_prefix}" | tr '[:upper:]' '[:lower:]')

# Only a release proper moves `latest`; anything with a suffix is a pre-release.
latest=false
[[ $tag =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] && latest=true

if [ "$mode" = merge ]; then
    [ -n "$digests_file" ] || { echo "merge needs --digests=FILE" >&2; exit 2; }
    : > "$digests_file"
    for name in "${images[@]}"; do
        ref="$prefix/mpa-$name"
        targets=(--tag "$ref:$tag")
        $latest && targets+=(--tag "$ref:latest")
        docker buildx imagetools create "${targets[@]}" "$ref:$tag-amd64" "$ref:$tag-arm64"
        digest=$(docker buildx imagetools inspect "$ref:$tag" --format '{{.Manifest.Digest}}')
        [[ $digest =~ ^sha256:[0-9a-f]{64}$ ]] || { echo "no digest for $ref:$tag: '$digest'" >&2; exit 1; }
        echo "mpa-$name $digest" >> "$digests_file"
    done
    echo "joined ${#images[@]} images under $prefix, tag $tag$($latest && echo ' and latest')"
    exit 0
fi

source_url="${GITHUB_SERVER_URL:-https://github.com}/${GITHUB_REPOSITORY:-}"
revision=$(git rev-parse HEAD)
suffix=${arch:+-$arch}

# Dockerfile and build context of each image.
dockerfile() { echo "deploy/Dockerfile.$1"; }
context() {
    case "$1" in
        gateway) echo js ;;          # the npm workspace root
        postgres) echo deploy ;;     # no source of ours in it
        *) echo . ;;
    esac
}

# The image's own shell, not its CMD: what each check runs is a question about
# the files in it. An image can build green and still be unusable.
inside() { docker run --rm --entrypoint sh "$1" -c "$2"; }

check() {
    local name=$1 ref=$2
    case "$name" in
        backend) inside "$ref" 'python -c "import backend.api"' ;;
        gateway) inside "$ref" 'test -s /usr/share/nginx/html/index.html && ls /usr/share/nginx/html/assets/*.js > /dev/null' ;;
        pdf-plugin) inside "$ref" 'tesseract --list-langs | grep -qx deu && python -c "import mpa_pdf_plugin.service"' ;;
        image-plugin) inside "$ref" 'python -c "import mpa_image_plugin.service"' ;;
        office-plugin) inside "$ref" 'python -c "import mpa_office_plugin.service"' ;;
        plaintext-plugin) inside "$ref" 'python -c "import mpa_plaintext_plugin.service"' ;;
        office-convert) inside "$ref" 'command -v soffice > /dev/null && python -c "import mpa_office_convert"' ;;
        postgres) inside "$ref" 'test -n "$(find /usr/lib/postgresql -name "pg_textsearch*.so" -print -quit)"' ;;
    esac
}

for name in "${images[@]}"; do
    ref="$prefix/mpa-$name:$tag$suffix"
    args=(--file "$(dockerfile "$name")"
        --label "org.opencontainers.image.source=$source_url"
        --label "org.opencontainers.image.revision=$revision"
        --label "org.opencontainers.image.version=$tag"
        --label "org.opencontainers.image.licenses=Apache-2.0"
        --tag "$ref")
    if [ "$name" = gateway ]; then
        args+=(--build-arg "VITE_COMPARISON_ELSEWHERE=${VITE_COMPARISON_ELSEWHERE:-}"
            --build-arg "MPA_BASE_PATH=${MPA_BASE_PATH:-}")
    fi
    echo "::group::build $ref"
    docker build "${args[@]}" "$(context "$name")"
    echo "::endgroup::"
    echo "::group::check $ref"
    check "$name" "$ref"
    echo "::endgroup::"
done

# A layer the images share is mounted from a repository it was pushed to a
# moment before, and GHCR does not always see it yet: the manifest is refused
# with "unknown blob". A push is idempotent, so it is tried again, later.
push_ref() {
    local attempt
    for attempt in 1 2 3 4; do
        docker push "$1" && return 0
        [ "$attempt" = 4 ] && break
        echo "push of $1 failed (attempt $attempt), trying again" >&2
        sleep $((attempt * 20))
    done
    return 1
}

if $push; then
    for name in "${images[@]}"; do
        push_ref "$prefix/mpa-$name:$tag$suffix"
    done
    echo "published ${#images[@]} images under $prefix, tag $tag$suffix"
else
    echo "built and checked ${#images[@]} images under $prefix, tag $tag$suffix (not pushed)"
fi
