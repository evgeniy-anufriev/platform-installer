package executionnode

import (
	"archive/tar"
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"platform-installer/internal/executionbundle"
)

const testImagePath = "runtime/artifacts/offline-images/0001.tar"

func imageTransferFixture(t *testing.T, setting string) executionbundle.ManifestInfo {
	t.Helper()
	root := t.TempDir()
	digest := "sha256:" + strings.Repeat("a", 64)
	image := executionbundle.ContainerImage{Reference: "example:v1", ArchiveRef: testImagePath, ImageID: digest,
		Platform: executionbundle.ImagePlatform{OS: "linux", Architecture: "amd64"}}
	alias := image
	alias.Reference = "example:latest"
	m := executionbundle.Manifest{APIVersion: "platform.installer/execution-bundle/v1alpha1",
		Kind: "ExecutionRuntimeBundle", BundleVersion: "1", CoreVersion: "1", BootstrapProtocol: executionbundle.ProtocolVersion,
		SchemaDigest: digest, CatalogDigest: digest, ContainerImages: []executionbundle.ContainerImage{image, alias},
		Platforms: []executionbundle.Platform{{OS: "redos", Version: "8", Architecture: "x86_64"}}}
	add := func(name, data string) {
		p := filepath.Join(root, name)
		if err := os.MkdirAll(filepath.Dir(p), 0700); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, []byte(data), 0600); err != nil {
			t.Fatal(err)
		}
		m.Components = append(m.Components, executionbundle.Component{Path: name, Size: int64(len(data)), SHA256: fmt.Sprintf("sha256:%x", sha256.Sum256([]byte(data)))})
	}
	if setting != "" {
		add(imageTransferDefaults, "platform_application_archive_images: "+setting+"\n")
	}
	add(testImagePath, "image payload")
	add("runtime/artifacts/other.tar", "ordinary artifact")
	data, err := json.Marshal(m)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(root, "manifest.yaml"), data, 0600); err != nil {
		t.Fatal(err)
	}
	bundle, err := executionbundle.InspectManifest(root)
	if err != nil {
		t.Fatal(err)
	}
	return bundle
}

type imageRunner struct {
	recordingRunner
	members   []string
	failImage bool
}

func (r *imageRunner) Run(ctx context.Context, name string, args []string, input []byte) ([]byte, error) {
	output, err := r.recordingRunner.Run(ctx, name, args, input)
	if name != "scp" {
		return output, err
	}
	if !strings.HasSuffix(args[len(args)-1], "/bundle.tar") {
		if r.failImage {
			return nil, io.ErrUnexpectedEOF
		}
		return output, err
	}
	file, err := os.Open(args[len(args)-2])
	if err != nil {
		return nil, err
	}
	defer file.Close()
	reader := tar.NewReader(file)
	for {
		header, err := reader.Next()
		if err == io.EOF {
			return output, nil
		}
		if err != nil {
			return nil, err
		}
		r.members = append(r.members, header.Name)
	}
}

func TestBundleImageTransfer(t *testing.T) {
	for _, setting := range []string{"", "false", "true", "invalid"} {
		t.Run("archive="+setting, func(t *testing.T) {
			bundle := imageTransferFixture(t, setting)
			runner := &imageRunner{}
			transport := OpenSSHTransport{Identity: fixedIdentity{}, Runner: runner}
			stage, _, err := transport.StageBundle(context.Background(), testNode(), bundle)
			if setting == "invalid" {
				if err == nil || len(runner.members) != 0 {
					t.Fatal("invalid setting ignored")
				}
				return
			}
			if err != nil {
				t.Fatal(err)
			}
			if !slices.Contains(runner.members, "runtime/artifacts/other.tar") ||
				slices.Contains(runner.members, testImagePath) != (setting == "true") {
				t.Fatal(runner.members)
			}
			if setting == "true" {
				if len(runner.calls) != 3 {
					t.Fatal("unexpected extra transfer")
				}
				return
			}
			if len(runner.calls) != 4 || runner.calls[2].name != "scp" {
				t.Fatal("expected exactly one direct transfer for both tags")
			}
			args := runner.calls[2].args
			if args[len(args)-2] != filepath.Join(bundle.Root, testImagePath) ||
				!strings.Contains(runner.calls[3].input, stage+"/"+testImagePath) {
				t.Fatal("incorrect image path")
			}
		})
	}
}

func TestDirectImageFailureDiscardsStage(t *testing.T) {
	bundle := imageTransferFixture(t, "false")
	runner := &imageRunner{failImage: true}
	transport := OpenSSHTransport{Identity: fixedIdentity{}, Runner: runner}
	if _, _, err := transport.StageBundle(context.Background(), testNode(), bundle); err == nil ||
		!strings.Contains(runner.calls[len(runner.calls)-1].input, "rm -rf") {
		t.Fatal("interrupted transfer must discard the stage")
	}
}

func TestPackedImagesTransferredAsOneOpaqueFile(t *testing.T) {
	bundle := imageTransferFixture(t, "true")
	manifest := bundle.Manifest
	payload := []byte("opaque to the workstation")
	manifest.ImageArchive = &executionbundle.Component{Path: executionbundle.ImageArchivePath,
		Size: int64(len(payload)), SHA256: fmt.Sprintf("sha256:%x", sha256.Sum256(payload))}
	if err := os.Remove(filepath.Join(bundle.Root, testImagePath)); err != nil {
		t.Fatal(err)
	}
	source := filepath.Join(bundle.Root, executionbundle.ImageArchivePath)
	if err := os.WriteFile(source, payload, 0600); err != nil {
		t.Fatal(err)
	}
	raw, err := json.Marshal(manifest)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(bundle.Root, "manifest.yaml"), raw, 0600); err != nil {
		t.Fatal(err)
	}
	validated, err := executionbundle.ValidateRoot(bundle.Root)
	if err != nil {
		t.Fatal(err)
	}
	runner := &imageRunner{}
	transport := OpenSSHTransport{Identity: fixedIdentity{}, Runner: runner}
	stage, _, err := transport.StageBundle(context.Background(), testNode(), executionbundle.ManifestInfo(validated))
	if err != nil {
		t.Fatal(err)
	}
	if len(runner.calls) != 4 || runner.calls[2].name != "scp" || slices.Contains(runner.members, testImagePath) ||
		slices.Contains(runner.members, executionbundle.ImageArchivePath) || !slices.Contains(runner.members, "runtime/artifacts/other.tar") {
		t.Fatal(runner.members)
	}
	args := runner.calls[2].args
	if args[len(args)-2] != source || !strings.HasSuffix(args[len(args)-1], stage+"/offline-images.tar.gz") {
		t.Fatal("expected a direct transfer of the original compressed file")
	}
}

type archiveRequestRunner struct {
	installedPrerequisitesRunner
	request bool
}

func (r *archiveRequestRunner) Run(ctx context.Context, name string, args []string, input []byte) ([]byte, error) {
	out, err := r.installedPrerequisitesRunner.Run(ctx, name, args, input)
	if r.request && strings.Contains(string(input), "PI_NEED_ARCHIVE") {
		r.request = false
		return []byte("PI_NEED_ARCHIVE\n"), io.ErrUnexpectedEOF
	}
	return out, err
}

func TestPackedArchiveSentOnlyOnNodeRequest(t *testing.T) {
	for _, request := range []bool{false, true} {
		bundle := imageTransferFixture(t, "")
		bootstrap := filepath.Join(bundle.Root, runtimeBootstrapComponent)
		if err := os.MkdirAll(filepath.Dir(bootstrap), 0700); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(bootstrap, nil, 0600); err != nil {
			t.Fatal(err)
		}
		bundle.Manifest.Components = append(bundle.Manifest.Components, executionbundle.Component{
			Path: runtimeBootstrapComponent, SHA256: installedOnlyBootstrapDigest,
		})
		bundle.Manifest.ImageArchive = &executionbundle.Component{Path: executionbundle.ImageArchivePath, Size: 1}
		if err := os.WriteFile(filepath.Join(bundle.Root, executionbundle.ImageArchivePath), []byte("x"), 0600); err != nil {
			t.Fatal(err)
		}
		runner := &archiveRequestRunner{request: request}
		tr := OpenSSHTransport{Identity: fixedIdentity{}, Runner: runner}
		ctx := context.Background()
		stage, fast, err := tr.StageBundle(ctx, testNode(), bundle)
		if err != nil || !fast || len(runner.calls) != 2 {
			t.Fatalf("stage: fast=%v err=%v calls=%d", fast, err, len(runner.calls))
		}
		if _, err := tr.ActivateStagedRuntime(ctx, testNode(), stage, bundle, fast); err != nil {
			t.Fatal(err)
		}
		calls := runner.calls
		if !request && len(calls) != 3 || request && (len(calls) != 5 || calls[3].name != "scp" ||
			!strings.HasSuffix(calls[3].args[len(calls[3].args)-1], "/offline-images.tar.gz")) {
			t.Fatalf("request=%v calls=%d", request, len(calls))
		}
	}
}
