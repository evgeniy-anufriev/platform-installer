package executionnode

import (
	"context"
	"errors"
	"fmt"
	"os"
	"path"
	"path/filepath"
	"strings"

	"gopkg.in/yaml.v3"
	"platform-installer/internal/executionbundle"
)

const imageTransferDefaults = "ansible-core/collections/ansible_collections/platform/core/roles/application_runtime/defaults/main.yml"

// Ansible is not running yet. Only the literal in the locked bundle applies.
func directBundleImages(bundle executionbundle.ManifestInfo) (map[string]bool, error) {
	images := bundleImageArchives(bundle)
	if bundle.Manifest.ImageArchive != nil {
		return images, nil
	}
	if len(images) == 0 {
		return nil, nil
	}
	for _, c := range bundle.Manifest.Components {
		if c.Path != imageTransferDefaults {
			continue
		}
		data, err := executionbundle.ReadVerifiedComponent(executionbundle.Verified(bundle), c.Path, 1<<20)
		if err != nil {
			return nil, err
		}
		var defaults struct {
			Archive any `yaml:"platform_application_archive_images"`
		}
		if err := yaml.Unmarshal(data, &defaults); err != nil {
			return nil, errors.New("EXECUTION_BUNDLE_IMAGE_TRANSFER_INVALID")
		}
		if defaults.Archive != nil {
			archive, ok := defaults.Archive.(bool)
			if !ok {
				return nil, errors.New("EXECUTION_BUNDLE_IMAGE_TRANSFER_INVALID")
			}
			if archive {
				return nil, nil
			}
		}
		break
	}
	return images, nil
}

// SCP opens a pathname itself. Reject links (including directory junctions)
// and check the size before starting each transfer.
func directImageSource(root string, c executionbundle.Component) (string, error) {
	invalid := errors.New("EXECUTION_BUNDLE_COMPONENT_INVALID")
	if (c.Path != executionbundle.ImageArchivePath && !strings.HasPrefix(c.Path, "runtime/artifacts/")) || !filepath.IsLocal(c.Path) ||
		path.Clean(c.Path) != c.Path || strings.ContainsAny(c.Path, "\\\r\n") {
		return "", invalid
	}
	source := root
	parts := strings.Split(c.Path, "/")
	for i, part := range parts {
		source = filepath.Join(source, part)
		info, err := os.Lstat(source)
		if err != nil || isUnsafeFilesystemLink(info) {
			return "", invalid
		}
		if i == len(parts)-1 {
			if !info.Mode().IsRegular() || info.Size() != c.Size {
				return "", invalid
			}
		} else if !info.IsDir() {
			return "", invalid
		}
	}
	return source, nil
}

func (t OpenSSHTransport) sendBundleImages(ctx context.Context, node Node, identity, stage string, bundle executionbundle.ManifestInfo, images map[string]bool) (string, error) {
	if archive := bundle.Manifest.ImageArchive; archive != nil {
		source, err := directImageSource(bundle.Root, *archive)
		if err != nil {
			return "", err
		}
		remote := path.Join(stage, executionbundle.ImageArchivePath)
		stop := t.observeArchive(ctx, node, remote, archive.Size)
		args := append(t.scpBase(node, identity), "-O", "--", source, t.destination(node, remote))
		_, err = t.run(ctx, "scp", args, nil)
		stop()
		if err == nil {
			reportPreparation(ctx, "STAGING", 0)
		}
		return "", err
	}
	var restore strings.Builder
	for i, c := range bundle.Manifest.Components {
		if !images[c.Path] {
			continue
		}
		if err := ctx.Err(); err != nil {
			return "", err
		}
		source, err := directImageSource(bundle.Root, c)
		if err != nil {
			return "", err
		}
		// Index zero is manifest.yaml in runtime_unpack.py. Never put an
		// operator-controlled name in the legacy SCP remote shell command.
		remote := path.Join(stage, fmt.Sprintf("image-%d", i+1))
		args := append(t.scpBase(node, identity), "-O", "--", source, t.destination(node, remote))
		if _, err := t.run(ctx, "scp", args, nil); err != nil {
			return "", err
		}
		target := path.Join(stage, c.Path)
		fmt.Fprintf(&restore, "mkdir -p -- %s\nmv -T -- %s %s\n", shellLiteral(path.Dir(target)), shellLiteral(remote), shellLiteral(target))
	}
	return restore.String(), nil
}
