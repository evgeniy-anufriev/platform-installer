package executionnode

import (
	_ "embed"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"

	"platform-installer/internal/executionbundle"
)

const runtimeBootstrapComponent = "ansible-core/tools/bootstrap_execution_runtime.sh"
const installedOnlyBootstrapDigest = "sha256:37d88a70b2c97cd6c35f52da73e1fb90c8698d0476d3f2e0e8d77ccca31d0a32"

//go:embed runtime_unpack.py
var runtimeUnpack string

func runtimeBootstrapMode(bundle executionbundle.ManifestInfo) string {
	for _, component := range bundle.Manifest.Components {
		if component.Path == runtimeBootstrapComponent {
			// Only skip the known script's INSTALLED branch. Other versions
			// may perform required work even with these packages installed.
			if component.SHA256 == installedOnlyBootstrapDigest {
				return "2"
			}
			return "1"
		}
	}
	return "0"
}

// Keep this read-only check in step with the fixed prerequisite set in
// bootstrap_execution_runtime.sh. The package transaction remains in Core.
const runtimeInstalledProbe = `
runtime_prerequisites_installed() {
    command -v dnf >/dev/null 2>&1 &&
    rpm -q python3 ansible-core openssl ca-certificates tar gzip >/dev/null 2>&1 &&
    command -v python3 >/dev/null 2>&1 &&
    command -v ansible-playbook >/dev/null 2>&1 &&
    command -v openssl >/dev/null 2>&1 &&
    command -v tar >/dev/null 2>&1 &&
    command -v gzip >/dev/null 2>&1
}
`

func shellLiteral(value string) string { return "'" + strings.ReplaceAll(value, "'", "'\"'\"'") + "'" }

func bundleImageArchives(bundle executionbundle.ManifestInfo) map[string]bool {
	// Only declared Docker payloads are size-only. A service artifact must
	// never lose its checksum if a manifest happens to reference it twice.
	imageArchives := make(map[string]bool, len(bundle.Manifest.ContainerImages))
	for _, image := range bundle.Manifest.ContainerImages {
		imageArchives[image.ArchiveRef] = true
	}
	for _, source := range bundle.Manifest.ArtifactSources {
		delete(imageArchives, source.Ref)
	}
	return imageArchives
}

// Bootstrap has no activation side effects. With installed prerequisites the
// activation phase verifies bytes as it writes a private root-owned candidate.
func (t OpenSSHTransport) runtimePreparationScripts(bundle executionbundle.ManifestInfo) (string, string) {
	imageArchives := bundleImageArchives(bundle)
	var checks strings.Builder
	var total, done, last int64
	for _, c := range bundle.Manifest.Components {
		total += c.Size
	}
	var packedSize int64
	var packedDigest string
	fmt.Fprintf(&checks, "expected_files=%d\n", len(bundle.Manifest.Components)+1)
	if archive := bundle.Manifest.ImageArchive; archive != nil {
		packedSize = archive.Size
		packedDigest = archive.SHA256
		// The cold candidate has only the base until Python is bootstrapped.
		fmt.Fprintf(&checks, "if [ \"$allow_cache\" = 0 ]; then expected_files=$((expected_files - %d)); fi\n", len(imageArchives))
	}
	checks.WriteString("[ \"$actual_files\" = \"$expected_files\" ] || exit 78\n")
	fmt.Fprintf(&checks, "printf '%%s  %%s\\n' %s manifest.yaml | sha256sum -c - >/dev/null\n", shellLiteral(strings.TrimPrefix(bundle.Digest, "sha256:")))
	for _, component := range bundle.Manifest.Components {
		file := shellLiteral(component.Path)
		deferred := packedSize > 0 && imageArchives[component.Path]
		if deferred {
			checks.WriteString("if [ \"$allow_cache\" = 1 ]; then\n")
		}
		fmt.Fprintf(&checks, "[ -f %s ] && [ ! -L %s ] && [ \"$(stat -c %%u -- %s)\" = 0 ] || exit 78\n", file, file, file)
		fmt.Fprintf(&checks, "[ \"$(stat -c %%s -- %s)\" = %d ] || exit 78\n", file, component.Size)
		if !imageArchives[component.Path] {
			fmt.Fprintf(&checks, "printf '%%s  %%s\\n' %s %s | sha256sum -c - >/dev/null || exit 78\n", shellLiteral(strings.TrimPrefix(component.SHA256, "sha256:")), file)
		}
		if deferred {
			checks.WriteString("fi\n")
			continue
		}
		done += component.Size
		if total > 0 {
			percent := int64(100 * float64(done) / float64(total))
			if percent > last && percent < 100 {
				fmt.Fprintf(&checks, "printf 'PI_VERIFY=%d\\n'\n", percent)
				last = percent
			}
		}
	}
	preparation := t.pathChecks() + t.fixedPaths(runtimePreparationCommon)
	common := strings.Replace(preparation+runtimeVerifyFunction, "__COMPONENT_CHECKS__", checks.String(), 1)
	manifestSize := int64(-1)
	if info, err := os.Stat(filepath.Join(bundle.Root, "manifest.yaml")); err == nil {
		manifestSize = info.Size()
	}
	files := append([]executionbundle.Component{{Path: "manifest.yaml", SHA256: bundle.Digest, Size: manifestSize}}, bundle.Manifest.Components...)
	// Component contains only strings and integers, which JSON always encodes.
	expected, _ := json.Marshal(files)
	archiveNames, _ := json.Marshal(imageArchives)
	unpack := fmt.Sprintf("packed_image_size=%d\nunpack_bundle() {\npython3 -I - \"$stage\" \"$candidate\" \"$1\" <<'PLATFORM_BUNDLE_UNPACK'\npacked_image_size = %d\npacked_digest = %q\n", packedSize, packedSize, packedDigest) +
		"verified_manifest = '" + base64.StdEncoding.EncodeToString(expected) + "'\nimage_archives = '" + base64.StdEncoding.EncodeToString(archiveNames) + "'\n" + runtimeUnpack + "\nPLATFORM_BUNDLE_UNPACK\n}\n"
	copyStage := `cp -R --no-dereference -- "$stage/." "$candidate/"`
	if packedSize > 0 {
		copyStage = `for item in "$stage"/* "$stage"/.[!.]* "$stage"/..?*; do
    [ -e "$item" ] || [ -L "$item" ] || continue
    [ "$item" != "$stage/offline-images.tar.gz" ] || continue
    cp -R --no-dereference -- "$item" "$candidate/"
done`
	}
	bootstrap := strings.Replace(runtimeBootstrapPhase, "__COPY_STAGE__", copyStage, 1)
	return preparation + bootstrap, common + runtimeInstalledProbe + unpack + runtimeActivationPhase
}

const runtimePreparationCommon = `set -eu
fail() { printf '%s\n' "$1" >&2; exit 78; }
[ "$#" = 8 ] || fail EXECUTION_RUNTIME_ARGUMENTS_INVALID
stage=$1; root=$2; bundle_digest=$3; bundle_version=$4; core_version=$5; protocol=$6; platforms=$7; bootstrap=$8
case "$stage:$root" in /var/tmp/platform-installer-bootstrap-*:/var/lib/platform-installer/runtime) ;; *) fail EXECUTION_BUNDLE_STAGE_INVALID ;; esac
nonce=${stage##*-}
id=${bundle_digest#sha256:}
case "$nonce:$id" in *[!0-9a-f:]*|:*) fail EXECUTION_BUNDLE_DIGEST_INVALID ;; esac
[ "${#nonce}" = 32 ] && [ "${#id}" = 64 ] && [ "$bundle_digest" = "sha256:$id" ] || fail EXECUTION_BUNDLE_DIGEST_INVALID
candidate=$root/releases/.prepare-$nonce
release=$root/releases/$id
[ "$(id -u)" = 0 ] || fail EXECUTION_BOOTSTRAP_NOT_ROOT
for directory in /var/lib/platform-installer "$root" "$root/releases" "$root/state"; do
    [ ! -L "$directory" ] || fail EXECUTION_RUNTIME_DIRECTORY_UNSAFE
    if [ -e "$directory" ]; then
        [ -d "$directory" ] || fail EXECUTION_RUNTIME_DIRECTORY_UNSAFE
        if [ "$directory" != "${root%/runtime}" ]; then
            [ "$(stat -c %u "$directory")" = 0 ] || fail EXECUTION_RUNTIME_DIRECTORY_UNSAFE
        fi
        mode=$(stat -c %a "$directory")
        [ "$((0$mode & 022))" = 0 ] || fail EXECUTION_RUNTIME_DIRECTORY_UNSAFE
    else
        mkdir -m 0750 -- "$directory"
    fi
done
command -v flock >/dev/null 2>&1 || fail EXECUTION_BOOTSTRAP_LOCK_TOOL_MISSING
[ ! -L "$root/state/prepare.lock" ] || fail EXECUTION_RUNTIME_LOCK_UNSAFE
if [ -e "$root/state/prepare.lock" ]; then
    [ -f "$root/state/prepare.lock" ] && [ "$(stat -c %u "$root/state/prepare.lock")" = 0 ] && [ "$(stat -c %h "$root/state/prepare.lock")" = 1 ] || fail EXECUTION_RUNTIME_LOCK_UNSAFE
    mode=$(stat -c %a "$root/state/prepare.lock")
    [ "$((0$mode & 022))" = 0 ] || fail EXECUTION_RUNTIME_LOCK_UNSAFE
fi
umask 077
exec 9>"$root/state/prepare.lock"
flock -n 9 || fail EXECUTION_RUNTIME_PREPARATION_BUSY
`

const runtimeVerifyFunction = `verify_bundle() (
    directory=$1
    allow_cache=${2-0}
    [ -d "$directory" ] && [ ! -L "$directory" ] && [ "$(stat -c %u "$directory")" = 0 ] || exit 78
    cd -- "$directory"
    [ -z "$(find . \( -type l -o \( ! -type f -a ! -type d \) \) -print -quit)" ] || exit 78
    [ -z "$(find . -perm /022 -print -quit)" ] || exit 78
    [ -z "$(find . ! -uid 0 -print -quit)" ] || exit 78
    if [ "$allow_cache" = 1 ]; then
        actual_files=$(find . -type f ! -path '*/__pycache__/*.pyc' -printf . | wc -c)
    else
        actual_files=$(find . -type f -printf . | wc -c)
    fi
    __COMPONENT_CHECKS__
)
`

const runtimeBootstrapPhase = `
[ -d "$stage" ] && [ ! -L "$stage" ] || fail EXECUTION_BUNDLE_STAGE_INVALID
[ ! -e "$candidate" ] && [ ! -L "$candidate" ] || fail EXECUTION_RUNTIME_CANDIDATE_EXISTS
# There is no package transaction on this path. The independent activation
# call rechecks installed prerequisites before it materializes the candidate.
if [ "$bootstrap" = 2 ] && [ -f "$stage/bundle.tar" ]; then exit 0; fi
success=0
diagnostic_code=EXECUTION_RUNTIME_CANDIDATE_COPY_FAILED
cleanup() { if [ "$success" = 0 ]; then printf '%s\n' "$diagnostic_code" >&2; rm -rf -- "$candidate"; fi; }
trap cleanup EXIT
trap 'exit 130' HUP INT TERM
install -d -m 0700 "$candidate"
__COPY_STAGE__
[ -z "$(find "$candidate" \( -type l -o \( ! -type f -a ! -type d \) \) -print -quit)" ] || fail EXECUTION_RUNTIME_CANDIDATE_UNSAFE
chown -R root:root -- "$candidate"
find "$candidate" -type d -exec chmod 0750 {} +
find "$candidate" -type f -exec chmod 0640 {} +
success=1
`

const runtimeActivationPhase = `
created=0; switching=0; success=0
diagnostic_code=EXECUTION_RUNTIME_STATE_INITIALIZATION_FAILED
backup=$root/state/.prepare-$nonce
[ ! -e "$backup" ] && [ ! -L "$backup" ] || fail EXECUTION_RUNTIME_BACKUP_EXISTS
install -d -m 0700 "$backup"
cleanup() {
    if [ "$success" = 0 ]; then printf '%s\n' "$diagnostic_code" >&2; fi
    if [ "$success" = 0 ] && [ "$switching" = 1 ]; then
        if [ -L "$backup/current" ]; then mv -Tf -- "$backup/current" "$root/current"; else rm -f -- "$root/current"; fi
        if [ -f "$backup/active" ]; then mv -f -- "$backup/active" "$root/state/active"; else rm -f -- "$root/state/active"; fi
    fi
    rm -rf -- "$candidate" "$backup"
    if [ "$success" = 0 ] && [ "$created" = 1 ]; then rm -rf -- "$release"; fi
}
trap cleanup EXIT
trap 'exit 130' HUP INT TERM
# Verify only the tree that will be used. On a same-digest retry the
# existing immutable release is selected instead of the unused stage.
reuse_images=0
verified_source=$candidate
if [ -e "$release" ] || [ -L "$release" ]; then
    printf 'PI_VERIFY=0\n'
    diagnostic_code=EXECUTION_RUNTIME_EXISTING_RELEASE_INVALID
    verify_bundle "$release" 1
    verified_source=$release
elif [ -e "$candidate" ] || [ -L "$candidate" ]; then
    printf 'PI_VERIFY=0\n'
    diagnostic_code=EXECUTION_RUNTIME_CANDIDATE_INVALID
    verify_bundle "$candidate"
else
    [ "$bootstrap" = 2 ] && runtime_prerequisites_installed || fail EXECUTION_BOOTSTRAP_PREREQUISITES_CHANGED
    [ -r /etc/os-release ] || fail EXECUTION_BOOTSTRAP_OS_RELEASE_MISSING
    . /etc/os-release
    architecture=$(uname -m)
    case "${ID-}:${VERSION_ID-}:$architecture" in *[!A-Za-z0-9._:-]*|::*|*:..:*|*:.:*) fail EXECUTION_BOOTSTRAP_PLATFORM_INVALID ;; esac
    [ "${ID-}:$architecture" = redos:x86_64 ] || fail EXECUTION_BOOTSTRAP_OS_UNSUPPORTED
    case " $platforms " in *" $ID:$VERSION_ID:$architecture "*) ;; *) fail EXECUTION_BOOTSTRAP_PLATFORM_MISMATCH ;; esac
    diagnostic_code=EXECUTION_RUNTIME_CANDIDATE_INVALID
    install -d -m 0750 "$candidate"
    if [ "$packed_image_size" -gt 0 ] && [ ! -e "$stage/offline-images.tar.gz" ]; then
        if ! unpack_bundle reuse; then
            printf 'PI_NEED_ARCHIVE\n'
            exit 78
        fi
        reuse_images=1
    fi
    printf 'PI_VERIFY=0\n'
    unpack_bundle base
fi
if [ "$bootstrap" != 2 ] || ! runtime_prerequisites_installed; then
    if [ "$bootstrap" != 0 ]; then
        diagnostic_code=EXECUTION_BOOTSTRAP_COMMAND_FAILED
        sh "$verified_source/ansible-core/tools/bootstrap_execution_runtime.sh" "$verified_source" "$platforms"
    else
        # Legacy bundles remain usable with manually installed prerequisites.
        command -v python3 >/dev/null 2>&1 && command -v ansible-playbook >/dev/null 2>&1 || fail EXECUTION_BOOTSTRAP_LEGACY_PREREQUISITES_MISSING
    fi
fi
if [ "$packed_image_size" -gt 0 ] && [ "$reuse_images" = 0 ] && [ "$verified_source" = "$candidate" ]; then
    diagnostic_code=EXECUTION_RUNTIME_CANDIDATE_INVALID
    unpack_bundle images
fi
printf 'PI_VERIFY=100\n'
diagnostic_code=EXECUTION_RUNTIME_STATE_INITIALIZATION_FAILED
printf 'PI_ACTIVATE\n'
if [ -e "$root/current" ] || [ -L "$root/current" ]; then
    [ -L "$root/current" ] || fail EXECUTION_RUNTIME_CURRENT_UNSAFE
    previous=$(readlink "$root/current")
    case "$previous" in "$root/releases/"*) ;; *) fail EXECUTION_RUNTIME_CURRENT_UNSAFE ;; esac
    cp -P -- "$root/current" "$backup/current"
fi
if [ -e "$root/state/active" ] || [ -L "$root/state/active" ]; then
    [ -f "$root/state/active" ] && [ ! -L "$root/state/active" ] && [ "$(stat -c %u "$root/state/active")" = 0 ] || fail EXECUTION_RUNTIME_ACTIVE_UNSAFE
    cp -p -- "$root/state/active" "$backup/active"
fi
if [ "$verified_source" = "$candidate" ]; then
    mv -- "$candidate" "$release"
    created=1
fi
diagnostic_code=EXECUTION_RUNTIME_PYTHON_INITIALIZATION_FAILED
env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$release/ansible-core/tools" python3 -c 'import sys; from execution_secret_output import _directory; from execution_lifecycle import EXECUTION_STATE_ROOT; EXECUTION_STATE_ROOT == sys.argv[1] or sys.exit(64); exec("with _directory(EXECUTION_STATE_ROOT, create=True):\n    pass")' "${root%/runtime}/execution"
diagnostic_code=EXECUTION_RUNTIME_CAPABILITY_CHECK_FAILED
env PYTHONDONTWRITEBYTECODE=1 ANSIBLE_CONFIG="$release/ansible-core/ansible.cfg" ANSIBLE_COLLECTIONS_PATH="$release/ansible-core/collections" ansible-playbook -i localhost, "$release/ansible-core/playbooks/execution-capabilities.yml" -e "platform_execution_runtime_root=$release" -e "platform_execution_bundle_digest=$bundle_digest" >/dev/null
printf 'BUNDLE_VERSION=%s\nBUNDLE_DIGEST=%s\nCORE_VERSION=%s\nPROTOCOL=%s\nANSIBLE=yes\nCAPABILITIES=yes\n' "$bundle_version" "$bundle_digest" "$core_version" "$protocol" > "$backup/new-active"
ln -s -- "$release" "$backup/new-current"
diagnostic_code=EXECUTION_RUNTIME_SWITCH_FAILED
switching=1
mv -Tf -- "$backup/new-current" "$root/current"
mv -f -- "$backup/new-active" "$root/state/active"
success=1
`

const runtimeCandidateCleanupScript = `set -eu
stage=$1
case "$stage" in /var/tmp/platform-installer-bootstrap-*) ;; *) exit 64 ;; esac
nonce=${stage##*-}
case "$nonce" in ''|*[!0-9a-f]*) exit 64 ;; esac
[ "${#nonce}" = 32 ] || exit 64
root=/var/lib/platform-installer/runtime
[ -d "$root/state" ] && [ ! -L "$root/state" ] && [ "$(stat -c %u "$root/state")" = 0 ] || exit 64
[ -f "$root/state/prepare.lock" ] && [ ! -L "$root/state/prepare.lock" ] || exit 64
exec 9>"$root/state/prepare.lock"
flock -n 9 || exit 75
candidate=$root/releases/.prepare-$nonce
[ ! -L "$root/releases" ] && [ ! -L "$candidate" ] || exit 64
if [ -e "$candidate" ]; then
    [ -d "$candidate" ] && [ "$(stat -c %u "$candidate")" = 0 ] || exit 64
    rm -rf -- "$candidate"
fi
`
