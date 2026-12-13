package executionnode

import (
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"testing"

	"platform-installer/internal/executionbundle"
)

func TestNativeVerifiedRuntimeUnpack(t *testing.T) {
	if runtime.GOOS != "linux" {
		t.Skip("requires the Execution Node Python runtime")
	}
	python, err := exec.LookPath("python3")
	if err != nil {
		t.Fatal(err)
	}
	script := `import base64, hashlib, io, tarfile, tempfile
from pathlib import Path

namespace = {"__name__": "runtime_unpack_test"}
exec(base64.b64decode("` + base64.StdEncoding.EncodeToString([]byte(runtimeUnpack)) + `"), namespace)
` + runtimeUnpackCases
	command := exec.Command(python, "-I", "-")
	command.Stdin = strings.NewReader(script)
	if output, err := command.CombinedOutput(); err != nil {
		t.Fatalf("verified unpack: %v\n%s", err, output)
	}
}

const runtimeUnpackCases = `
value = b"component"
files = [{"path": "runtime/file", "sha256": "sha256:" + hashlib.sha256(value).hexdigest(), "size": len(value)}]

def entry(archive, name, data, kind=tarfile.REGTYPE):
    member = tarfile.TarInfo(name)
    member.type = kind
    member.size = len(data)
    archive.addfile(member, io.BytesIO(data))

image = "runtime/artifacts/offline-images/0001.tar"
files.append(dict(files[0], path=image))
for case in ("valid", "corrupt", "extra", "unsafe", "extension", "short-image", "unindexed",
             "direct", "direct-short", "direct-link", "direct-missing"):
    with tempfile.TemporaryDirectory() as directory:
        stage = Path(directory)
        candidate = stage / "candidate"
        candidate.mkdir()
        with tarfile.open(stage / "bundle.tar", "w") as archive:
            entry(archive, "runtime/file", b"corrupted" if case == "corrupt" else value)
            if not case.startswith("direct"):
                entry(archive, image, b"short" if case == "short-image" else b"corrupted")
            elif case == "direct-link":
                (stage / "image-1").symlink_to(stage / "bundle.tar")
            elif case != "direct-missing":
                (stage / "image-1").write_bytes(b"short" if case == "direct-short" else b"corrupted")
            if case == "extra":
                entry(archive, "unexpected", value)
            if case == "unsafe":
                entry(archive, "../escape", value)
            if case == "extension":
                entry(archive, "pax", b"0" * 65537, tarfile.XHDTYPE)
        try:
            namespace["verified_unpack"](stage, candidate, files, [] if case == "unindexed" else [image])
        except (KeyError, ValueError, OSError):
            assert case not in ("valid", "direct"), case
        else:
            assert case in ("valid", "direct"), case
            assert (candidate / image).read_bytes() == b"corrupted"
            assert (candidate / "runtime/file").read_bytes() == value
            assert (candidate / "runtime/packages").is_dir()
            assert (candidate / "runtime/python").is_dir()
        assert not (stage / "escape").exists()

for case in ("valid", "corrupt", "missing", "extra", "unsafe", "link", "duplicate", "wrong-size"):
    with tempfile.TemporaryDirectory() as directory:
        stage = Path(directory)
        candidate = stage / "candidate"
        candidate.mkdir()
        with tarfile.open(stage / "bundle.tar", "w") as archive:
            entry(archive, "runtime/file", value)
        packed = stage / "offline-images.tar.gz"
        with tarfile.open(packed, "w:gz") as archive:
            if case != "missing":
                entry(archive, image, b"short" if case == "wrong-size" else value,
                      tarfile.SYMTYPE if case == "link" else tarfile.REGTYPE)
            if case in ("extra", "unsafe", "duplicate"):
                entry(archive, {"extra":"runtime/file", "unsafe":"../escape", "duplicate":image}[case], value)
        if case == "corrupt":
            raw = bytearray(packed.read_bytes())
            raw[-8] ^= 1
            packed.write_bytes(raw)
        args = stage, candidate, files, [image], packed.stat().st_size
        namespace["verified_unpack"](*args)
        assert not (candidate / image).exists()
        try:
            namespace["verified_unpack"](*args, images_only=True)
        except (KeyError, ValueError, OSError):
            assert case != "valid", case
        else:
            assert case == "valid", case
            assert (candidate / image).read_bytes() == value
        assert (candidate / "runtime/file").read_bytes() == value
        assert not (stage / "escape").exists()
`

func TestNativePackedImageReuse(t *testing.T) {
	if runtime.GOOS != "linux" || os.Geteuid() != 0 {
		t.Skip("requires Linux root in isolated QA workspace")
	}
	script := `import base64, hashlib, json, os, tempfile
from pathlib import Path
namespace = {"__name__": "runtime_unpack_test"}
exec(base64.b64decode("` + base64.StdEncoding.EncodeToString([]byte(runtimeUnpack)) + `"), namespace)
os.umask(0o027)
name = "runtime/artifacts/offline-images/0001.tar"
digest = "sha256:" + "a"*64
component = {"path": name, "size": 3, "sha256": digest}
archive = {"path": "offline-images.tar.gz", "size": 1234, "sha256": digest}
manifest = json.dumps({"components": [component], "imageArchive": archive,
                       "containerImages": [{"archiveRef": name}]}).encode()
for case in ("match", "changed", "missing", "short", "link", "writable", "bad-manifest", "different-component"):
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        old = root / "releases" / hashlib.sha256(manifest).hexdigest()
        candidate = old.parent / ".prepare-test"
        source = old / name
        source.parent.mkdir(parents=True)
        candidate.mkdir()
        (root / "current").symlink_to(old)
        (old / "manifest.yaml").write_bytes(manifest + (b" " if case == "bad-manifest" else b""))
        if case == "link":
            (old / "other").write_bytes(b"abc")
            source.symlink_to(old / "other")
        elif case != "missing":
            source.write_bytes(b"a" if case == "short" else b"abc")
        if case == "writable":
            source.chmod(0o666)
        changed = "sha256:" + "b"*64
        entry = dict(component, sha256=changed) if case == "different-component" else component
        try:
            namespace["reuse_images"](candidate, [entry], [name], 1234, changed if case == "changed" else digest)
        except (ValueError, OSError):
            assert case != "match", case
            assert not (candidate / name).exists()
        else:
            assert case == "match", case
            assert (candidate / name).samefile(source)
            source.unlink()
            assert (candidate / name).read_bytes() == b"abc"
`
	command := exec.Command("python3", "-I", "-")
	command.Stdin = strings.NewReader(script)
	if output, err := command.CombinedOutput(); err != nil {
		t.Fatalf("packed image reuse: %v\n%s", err, output)
	}
}

type bootstrapCancelRunner struct {
	calls  []recordedCommand
	cancel context.CancelFunc
}

func (r *bootstrapCancelRunner) Run(_ context.Context, name string, args []string, input []byte) ([]byte, error) {
	r.calls = append(r.calls, recordedCommand{name, args, string(input)})
	if len(r.calls) == 1 {
		r.cancel()
	}
	return nil, nil
}

func TestCancelledBootstrapNeverDispatchesActivation(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	runner := &bootstrapCancelRunner{cancel: cancel}
	transport := OpenSSHTransport{Identity: fixedIdentity{}, Runner: runner}
	_, err := transport.ActivateStagedRuntime(ctx, testNode(), "/var/tmp/platform-installer-bootstrap-"+strings.Repeat("a", 32), executionbundle.ManifestInfo{Digest: "sha256:" + strings.Repeat("b", 64)}, false)
	if !errors.Is(err, context.Canceled) {
		t.Fatalf("err=%v", err)
	}
	for _, call := range runner.calls {
		if strings.Contains(call.input, "switching=1") {
			t.Fatal("cancelled request activated runtime")
		}
	}
}

func TestPlannedInstalledRuntimeActivatesWithOnePrivilegedCall(t *testing.T) {
	runner := &recordingRunner{}
	transport := OpenSSHTransport{Identity: fixedIdentity{}, Runner: runner}
	bundle := executionbundle.ManifestInfo{
		Digest: "sha256:" + strings.Repeat("a", 64),
		Manifest: executionbundle.Manifest{Components: []executionbundle.Component{
			{Path: runtimeBootstrapComponent, SHA256: installedOnlyBootstrapDigest},
		}},
	}
	_, err := transport.ActivateStagedRuntime(context.Background(), testNode(), "/var/tmp/platform-installer-bootstrap-"+strings.Repeat("b", 32), bundle, true)
	if err != nil {
		t.Fatal(err)
	}
	if len(runner.calls) != 1 || !strings.Contains(runner.calls[0].input, "runtime_prerequisites_installed || fail") || !strings.Contains(runner.calls[0].input, "execution-capabilities.yml") {
		t.Fatal("expected one activation call with fresh prerequisite and capability checks")
	}
}

type noTarRunner struct{ recordingRunner }

func (r *noTarRunner) Run(ctx context.Context, name string, args []string, input []byte) ([]byte, error) {
	result, err := r.recordingRunner.Run(ctx, name, args, input)
	if strings.Contains(string(input), "TAR=1") {
		return []byte("TAR=0\n"), nil
	}
	return result, err
}

func TestBundleWithoutTarUsesExistingDirectoryTransfer(t *testing.T) {
	root := t.TempDir()
	for _, dir := range []string{"ansible-core", "catalog", "contracts", "runtime", "services"} {
		if err := os.Mkdir(filepath.Join(root, dir), 0700); err != nil {
			t.Fatal(err)
		}
	}
	if err := os.WriteFile(filepath.Join(root, "manifest.yaml"), []byte("fixture"), 0600); err != nil {
		t.Fatal(err)
	}
	runner := &noTarRunner{}
	transport := OpenSSHTransport{Identity: fixedIdentity{}, Runner: runner}
	_, _, err := transport.StageBundle(context.Background(), testNode(), executionbundle.ManifestInfo{Root: root})
	if err != nil {
		t.Fatal(err)
	}
	copies := 0
	for _, call := range runner.calls {
		if call.name == "scp" {
			copies++
			if strings.Contains(strings.Join(call.args, " "), "bundle.tar") {
				t.Fatal("tar archive used without tar")
			}
		}
	}
	if copies != 6 {
		t.Fatalf("directory/manifest copies=%d", copies)
	}
}

func TestPreparationDisclosesRuntimePackageStep(t *testing.T) {
	for _, step := range preparationSteps(Unprepared) {
		if step.ID == "ensure-runtime-packages" {
			return
		}
	}
	t.Fatal("runtime package installation absent from preparation plan")
}

func TestNativeRuntimeActivationCustodyCommandParses(t *testing.T) {
	if runtime.GOOS != "linux" {
		t.Skip("requires the Execution Node Python runtime")
	}
	python, err := exec.LookPath("python3")
	if err != nil {
		t.Fatal(err)
	}
	var custodyCommand string
	for _, line := range strings.Split(runtimeActivationPhase, "\n") {
		if strings.Contains(line, "from execution_secret_output import _directory") {
			custodyCommand = line
		}
	}
	if custodyCommand == "" {
		t.Fatal("custody initialization command missing")
	}
	bin := t.TempDir()
	// Compile the exact payload received after shell quoting, without executing
	// the imports or accessing the real execution-state directory.
	validator := `import ast, sys
tree = ast.parse(sys.argv[1])
compile(tree, "<runtime-custody>", "exec")
calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "exec"]
assert len(calls) == 1
compile(ast.literal_eval(calls[0].args[0]), "<runtime-custody-exec>", "exec")`
	shim := "#!/bin/sh\n[ \"$1\" = -c ] || exit 65\nexec " + shellLiteral(python) + " -c " + shellLiteral(validator) + " \"$2\"\n"
	if err := os.WriteFile(filepath.Join(bin, "python3"), []byte(shim), 0700); err != nil {
		t.Fatal(err)
	}
	command := exec.Command("sh", "-c", custodyCommand)
	command.Env = append(os.Environ(), "PATH="+bin+":"+os.Getenv("PATH"), "release="+t.TempDir())
	if output, err := command.CombinedOutput(); err != nil {
		t.Fatalf("custody command did not parse: %v: %s", err, output)
	}
	// The former escaped closing quote is valid outer Python but invalid exec input.
	broken := strings.Replace(custodyCommand, `pass")`, `pass\")`, 1)
	if broken == custodyCommand {
		t.Fatal("could not reconstruct former malformed payload")
	}
	command = exec.Command("sh", "-c", broken)
	command.Env = append(os.Environ(), "PATH="+bin+":"+os.Getenv("PATH"), "release="+t.TempDir())
	if output, err := command.CombinedOutput(); err == nil || !strings.Contains(string(output), "SyntaxError") {
		t.Fatalf("former payload must fail syntax validation: %v: %s", err, output)
	}
}

func TestNativeRuntimeActivationPreservesReleaseAndSerializesAttempts(t *testing.T) {
	if runtime.GOOS != "linux" || os.Geteuid() != 0 {
		t.Skip("requires Linux root in isolated QA workspace")
	}
	t.Run("individual", func(t *testing.T) { testRuntimeActivation(t, false) })
	t.Run("packed", func(t *testing.T) { testRuntimeActivation(t, true) })
}

func testRuntimeActivation(t *testing.T, packed bool) {
	root := t.TempDir()
	base := filepath.Join(root, "varlib", "platform-installer")
	managed := filepath.Join(base, "runtime")
	stage := filepath.Join(root, "stage-"+strings.Repeat("a", 32))
	old := filepath.Join(managed, "releases", strings.Repeat("b", 64))
	for _, dir := range []string{stage, old, filepath.Join(managed, "state"), filepath.Join(root, "bin")} {
		if err := os.MkdirAll(dir, 0750); err != nil {
			t.Fatal(err)
		}
	}
	active := []byte("previous active metadata\n")
	if err := os.WriteFile(filepath.Join(old, "sentinel"), []byte("previous release"), 0640); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(managed, "state", "active"), active, 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(old, filepath.Join(managed, "current")); err != nil {
		t.Fatal(err)
	}
	files := map[string][]byte{runtimeBootstrapComponent: []byte("#!/bin/sh\nexit 0\n"), "ansible-core/playbooks/execution-capabilities.yml": []byte("fixture"), "ansible-core/tools/execution_lifecycle.py": []byte("fixture")}
	bundle := executionbundle.ManifestInfo{Manifest: executionbundle.Manifest{BundleVersion: "test", CoreVersion: "0.1.0", BootstrapProtocol: "v1alpha1", Platforms: []executionbundle.Platform{{OS: "redos", Version: "8", Architecture: "x86_64"}}}}
	const archive = "runtime/artifacts/offline-images/0001.tar"
	files[archive] = []byte("test image")
	bundle.Manifest.ContainerImages = []executionbundle.ContainerImage{{ArchiveRef: archive}}
	for relative, data := range files {
		target := filepath.Join(stage, filepath.FromSlash(relative))
		if err := os.MkdirAll(filepath.Dir(target), 0750); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(target, data, 0640); err != nil {
			t.Fatal(err)
		}
		sum := sha256.Sum256(data)
		if relative == archive {
			sum = sha256.Sum256([]byte("different!"))
		}
		bundle.Manifest.Components = append(bundle.Manifest.Components, executionbundle.Component{Path: relative, Size: int64(len(data)), SHA256: "sha256:" + hex.EncodeToString(sum[:])})
	}
	manifest := []byte("fixture manifest")
	sum := sha256.Sum256(manifest)
	bundle.Digest = "sha256:" + hex.EncodeToString(sum[:])
	if err := os.WriteFile(filepath.Join(stage, "manifest.yaml"), manifest, 0640); err != nil {
		t.Fatal(err)
	}
	if packed {
		cmd := exec.Command("tar", "-czf", executionbundle.ImageArchivePath, archive)
		cmd.Dir = stage
		if err := cmd.Run(); err != nil {
			t.Fatal(err)
		}
		if err := os.Remove(filepath.Join(stage, archive)); err != nil {
			t.Fatal(err)
		}
		info, err := os.Stat(filepath.Join(stage, executionbundle.ImageArchivePath))
		if err != nil {
			t.Fatal(err)
		}
		bundle.Manifest.ImageArchive = &executionbundle.Component{Path: executionbundle.ImageArchivePath, Size: info.Size()}
	}
	for name, script := range map[string]string{"python3": "#!/bin/sh\nif [ \"$1\" = -I ]; then exec /usr/bin/python3 \"$@\"; fi\nexit 0\n", "ansible-playbook": "#!/bin/sh\n[ \"${CAP_FAIL:-0}\" = 0 ]\n"} {
		if err := os.WriteFile(filepath.Join(root, "bin", name), []byte(script), 0700); err != nil {
			t.Fatal(err)
		}
	}
	bootstrap, activation := (OpenSSHTransport{}).runtimePreparationScripts(bundle)
	adapt := func(script string) string {
		script = strings.ReplaceAll(script, "/var/lib/platform-installer", base)
		return strings.ReplaceAll(script, "/var/tmp/platform-installer-bootstrap-", filepath.Join(root, "stage-"))
	}
	args := []string{stage, managed, bundle.Digest, "test", "0.1.0", "v1alpha1", "redos:8:x86_64", "1"}
	run := func(script string, fail bool) error {
		command := exec.Command("sh", append([]string{"-s", "--"}, args...)...)
		command.Stdin = strings.NewReader(adapt(script))
		command.Env = append(os.Environ(), "PATH="+filepath.Join(root, "bin")+":"+os.Getenv("PATH"))
		if fail {
			command.Env = append(command.Env, "CAP_FAIL=1")
		}
		output, err := command.CombinedOutput()
		if err != nil {
			t.Logf("bounded fixture result: %s", output)
		}
		return err
	}
	if err := run(bootstrap, false); err != nil {
		t.Fatal(err)
	}
	if err := run(activation, true); err == nil {
		t.Fatal("failed capabilities accepted")
	}
	current, err := os.Readlink(filepath.Join(managed, "current"))
	if err != nil || current != old {
		t.Fatal("failed candidate switched current")
	}
	observed, _ := os.ReadFile(filepath.Join(managed, "state", "active"))
	if string(observed) != string(active) {
		t.Fatal("failed candidate replaced metadata")
	}
	if err := run(bootstrap, false); err != nil {
		t.Fatal(err)
	}
	if err := run(activation, false); err != nil {
		t.Fatal(err)
	}
	current, _ = os.Readlink(filepath.Join(managed, "current"))
	if data, err := os.ReadFile(filepath.Join(current, archive)); err != nil || string(data) != "test image" {
		t.Fatal("Docker archive missing from active release", err)
	}
	if _, err := os.Stat(filepath.Join(current, executionbundle.ImageArchivePath)); !os.IsNotExist(err) {
		t.Fatal("distribution archive duplicated in active release")
	}
	committed, _ := os.ReadFile(filepath.Join(managed, "state", "active"))
	contents, _ := os.ReadFile(filepath.Join(current, runtimeBootstrapComponent))
	if err := run(bootstrap, false); err != nil {
		t.Fatal(err)
	}
	if err := run(activation, true); err == nil {
		t.Fatal("same-digest failing handshake accepted")
	}
	now, _ := os.Readlink(filepath.Join(managed, "current"))
	metadata, _ := os.ReadFile(filepath.Join(managed, "state", "active"))
	bytes, _ := os.ReadFile(filepath.Join(current, runtimeBootstrapComponent))
	if now != current || string(metadata) != string(committed) || string(bytes) != string(contents) {
		t.Fatal("same digest retry damaged active runtime")
	}
	lock := exec.Command("flock", "-x", filepath.Join(managed, "state", "prepare.lock"), "sh", "-c", "echo LOCKED; read answer")
	stdin, err := lock.StdinPipe()
	if err != nil {
		t.Fatal(err)
	}
	pipe, err := lock.StdoutPipe()
	if err != nil {
		t.Fatal(err)
	}
	if err = lock.Start(); err != nil {
		t.Fatal(err)
	}
	buffer := make([]byte, 7)
	if _, err = pipe.Read(buffer); err != nil {
		t.Fatal(err)
	}
	defer func() { _ = stdin.Close(); _ = lock.Wait() }()
	if err := run(bootstrap, false); err == nil {
		t.Fatal("overlapping preparation ignored lock")
	}
	now, _ = os.Readlink(filepath.Join(managed, "current"))
	if now != current {
		t.Fatal("overlapping preparation switched current")
	}
}
