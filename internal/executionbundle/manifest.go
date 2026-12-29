// Package executionbundle validates the offline runtime directory distributed
// beside the Installer. It is intentionally limited to bundle integrity and
// compatibility; it contains no infrastructure or service semantics.
package executionbundle

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"math"
	"os"
	"path/filepath"
	"sort"
	"strings"

	"gopkg.in/yaml.v3"
)

const ProtocolVersion = "v1alpha1"
const ImageArchivePath = "offline-images.tar.gz"

type Manifest struct {
	APIVersion        string      `yaml:"apiVersion" json:"apiVersion"`
	Kind              string      `yaml:"kind" json:"kind"`
	BundleVersion     string      `yaml:"bundleVersion" json:"bundleVersion"`
	BuiltAt           string      `yaml:"builtAt,omitempty" json:"builtAt,omitempty"`
	BootstrapProtocol string      `yaml:"bootstrapProtocol" json:"bootstrapProtocol"`
	CoreVersion       string      `yaml:"coreVersion" json:"coreVersion"`
	CatalogDigest     string      `yaml:"catalogDigest" json:"catalogDigest"`
	SchemaDigest      string      `yaml:"schemaDigest" json:"schemaDigest"`
	Platforms         []Platform  `yaml:"platforms" json:"platforms"`
	Components        []Component `yaml:"components" json:"components"`
	// ArtifactSources is an optional, integrity-bound index for the exact
	// offline payloads in this immutable bundle.  It is deliberately metadata
	// only: Core owns requirement matching and no absolute host path appears in
	// the index.
	ArtifactSources []ArtifactSource `yaml:"artifactSources,omitempty" json:"artifactSources,omitempty"`
	ContainerImages []ContainerImage `yaml:"containerImages,omitempty" json:"containerImages,omitempty"`
	// ImageArchive replaces the indexed Docker files only in the distribution.
	// Components describes the final layout on the Execution Node.
	ImageArchive *Component `yaml:"imageArchive,omitempty" json:"imageArchive,omitempty"`
}

type ImagePlatform struct {
	OS           string `yaml:"os" json:"os"`
	Architecture string `yaml:"architecture" json:"architecture"`
	Variant      string `yaml:"variant,omitempty" json:"variant,omitempty"`
}

// ArchiveRef points to Components, which alone owns archive size/checksum.
type ContainerImage struct {
	Reference  string        `yaml:"reference" json:"reference"`
	ImageID    string        `yaml:"imageId" json:"imageId"`
	Platform   ImagePlatform `yaml:"platform" json:"platform"`
	ArchiveRef string        `yaml:"archiveRef" json:"archiveRef"`
}

type Platform struct {
	OS           string `yaml:"os" json:"os"`
	Version      string `yaml:"version" json:"version"`
	Architecture string `yaml:"architecture" json:"architecture"`
}

type Component struct {
	Path   string `yaml:"path" json:"path"`
	SHA256 string `yaml:"sha256" json:"sha256"`
	Size   int64  `yaml:"size" json:"size"`
}

type ArtifactSource struct {
	ServiceType   string `yaml:"serviceType" json:"serviceType"`
	RequirementID string `yaml:"requirementId" json:"requirementId"`
	Name          string `yaml:"name" json:"name"`
	Version       string `yaml:"version" json:"version"`
	OS            string `yaml:"os" json:"os"`
	Architecture  string `yaml:"architecture" json:"architecture"`
	Digest        string `yaml:"digest" json:"digest"`
	Ref           string `yaml:"ref" json:"ref"`
	SHA256        string `yaml:"sha256" json:"sha256"`
	Size          int64  `yaml:"size" json:"size"`
	Type          string `yaml:"type" json:"type"`
}

type Verified struct {
	Root         string
	Manifest     Manifest
	Digest       string
	rootIdentity string
}

// ManifestInfo describes a candidate. It provides no proof of component bytes.
type ManifestInfo Verified

// InspectManifest validates metadata without opening any payload files.
func InspectManifest(root string) (ManifestInfo, error) {
	root, err := filepath.Abs(root)
	if err != nil {
		return ManifestInfo{}, fmt.Errorf("resolve bundle root: %w", err)
	}
	info, err := os.Stat(root)
	if err != nil || !info.IsDir() {
		return ManifestInfo{}, errors.New("EXECUTION_BUNDLE_ROOT_INVALID")
	}
	rootIdentity, err := verifiedRootIdentity(root)
	if err != nil {
		return ManifestInfo{}, errors.New("EXECUTION_BUNDLE_ROOT_INVALID")
	}
	data, err := readBundleManifest(root)
	if err != nil {
		return ManifestInfo{}, errors.New("EXECUTION_BUNDLE_MANIFEST_MISSING")
	}
	var manifest Manifest
	if err := yaml.Unmarshal(data, &manifest); err != nil {
		return ManifestInfo{}, errors.New("EXECUTION_BUNDLE_MANIFEST_INVALID")
	}
	if manifest.APIVersion != "platform.installer/execution-bundle/v1alpha1" || manifest.Kind != "ExecutionRuntimeBundle" || manifest.BundleVersion == "" || manifest.BootstrapProtocol != ProtocolVersion || manifest.CoreVersion == "" || !digestValid(manifest.CatalogDigest) || !digestValid(manifest.SchemaDigest) {
		return ManifestInfo{}, errors.New("EXECUTION_BUNDLE_MANIFEST_INVALID")
	}
	if len(manifest.Platforms) == 0 || len(manifest.Components) == 0 {
		return ManifestInfo{}, errors.New("EXECUTION_BUNDLE_CONTENT_MISSING")
	}
	for _, platform := range manifest.Platforms {
		if !safeToken(platform.OS) || !safeToken(platform.Version) || !safeToken(platform.Architecture) {
			return ManifestInfo{}, errors.New("EXECUTION_BUNDLE_PLATFORM_INVALID")
		}
	}
	paths := make(map[string]bool, len(manifest.Components))
	components := append([]Component(nil), manifest.Components...)
	sort.Slice(components, func(i, j int) bool { return components[i].Path < components[j].Path })
	if !equalComponents(components, manifest.Components) {
		return ManifestInfo{}, errors.New("EXECUTION_BUNDLE_MANIFEST_NOT_DETERMINISTIC")
	}
	var total int64
	for _, component := range manifest.Components {
		if !safeRelative(component.Path) || paths[component.Path] || !digestValid(component.SHA256) || component.Size < 0 || component.Size > math.MaxInt64-total {
			return ManifestInfo{}, errors.New("EXECUTION_BUNDLE_COMPONENT_INVALID")
		}
		total += component.Size
		paths[component.Path] = true
		path := filepath.Join(root, filepath.FromSlash(component.Path))
		if !contained(root, path) {
			return ManifestInfo{}, errors.New("EXECUTION_BUNDLE_COMPONENT_PATH_INVALID")
		}
	}
	if err := validateArtifactSources(manifest.ArtifactSources, manifest.Components); err != nil {
		return ManifestInfo{}, err
	}
	seenImages := map[string]bool{}
	for _, image := range manifest.ContainerImages {
		key := image.Reference + "\x00" + image.Platform.OS + "\x00" + image.Platform.Architecture + "\x00" + image.Platform.Variant
		if image.Reference == "" || !digestValid(image.ImageID) || image.Platform.OS != "linux" ||
			(image.Platform.Architecture != "amd64" && image.Platform.Architecture != "arm64") ||
			!paths[image.ArchiveRef] || !strings.HasPrefix(image.ArchiveRef, "runtime/artifacts/") || seenImages[key] {
			return ManifestInfo{}, errors.New("EXECUTION_BUNDLE_CONTAINER_IMAGE_INVALID")
		}
		seenImages[key] = true
	}
	if archive := manifest.ImageArchive; archive != nil {
		if archive.Path != ImageArchivePath || paths[archive.Path] || archive.Size <= 0 ||
			!digestValid(archive.SHA256) || len(manifest.ContainerImages) == 0 {
			return ManifestInfo{}, errors.New("EXECUTION_BUNDLE_IMAGE_ARCHIVE_INVALID")
		}
		for _, image := range manifest.ContainerImages {
			if !strings.HasPrefix(image.ArchiveRef, "runtime/artifacts/offline-images/") {
				return ManifestInfo{}, errors.New("EXECUTION_BUNDLE_IMAGE_ARCHIVE_INVALID")
			}
		}
		for _, source := range manifest.ArtifactSources {
			if strings.HasPrefix(source.Ref, "runtime/artifacts/offline-images/") {
				return ManifestInfo{}, errors.New("EXECUTION_BUNDLE_IMAGE_ARCHIVE_INVALID")
			}
		}
	}
	return ManifestInfo{Root: root, Manifest: manifest, Digest: bytesDigest(data), rootIdentity: rootIdentity}, nil
}

func ValidateRoot(root string) (Verified, error) {

	info, err := InspectManifest(root)
	if err != nil {
		return Verified{}, err
	}
	components := info.Manifest.Components
	if archive := info.Manifest.ImageArchive; archive != nil {
		images := make(map[string]bool)
		for _, image := range info.Manifest.ContainerImages {
			images[image.ArchiveRef] = true
		}
		components = []Component{*archive}
		for _, c := range info.Manifest.Components {
			if !images[c.Path] {
				components = append(components, c)
			}
		}
	}
	for _, component := range components {
		path := filepath.Join(info.Root, filepath.FromSlash(component.Path))
		info, err := os.Lstat(path)
		if err != nil {
			return Verified{}, errors.New("EXECUTION_BUNDLE_COMPONENT_MISSING")
		}
		if info.Mode()&os.ModeSymlink != 0 || !info.Mode().IsRegular() {
			return Verified{}, errors.New("EXECUTION_BUNDLE_COMPONENT_UNSAFE")
		}
		if info.Size() != component.Size {
			return Verified{}, errors.New("EXECUTION_BUNDLE_COMPONENT_CHECKSUM_MISMATCH")
		}
		digest, err := fileDigest(path)
		if err != nil || digest != component.SHA256 {
			return Verified{}, errors.New("EXECUTION_BUNDLE_COMPONENT_CHECKSUM_MISMATCH")
		}
	}
	if err := info.RecheckManifest(info.Root); err != nil {
		return Verified{}, err
	}
	return Verified(info), nil
}

func validateArtifactSources(sources []ArtifactSource, components []Component) error {
	if len(sources) > 256 {
		return errors.New("EXECUTION_BUNDLE_ARTIFACT_SOURCE_INVALID")
	}
	byPath := make(map[string]Component, len(components))
	for _, component := range components {
		byPath[component.Path] = component
	}
	ordered := append([]ArtifactSource(nil), sources...)
	sort.Slice(ordered, func(i, j int) bool {
		return artifactSourceKey(ordered[i]) < artifactSourceKey(ordered[j])
	})
	if len(sources) != 0 && !equalArtifactSources(ordered, sources) {
		return errors.New("EXECUTION_BUNDLE_MANIFEST_NOT_DETERMINISTIC")
	}
	seen := map[string]bool{}
	for _, source := range sources {
		if !safeToken(source.ServiceType) || !safeToken(source.RequirementID) || !safeToken(source.Name) || !safeToken(source.Version) || !safeToken(source.OS) || !safeToken(source.Architecture) || !safeRelative(source.Ref) || !strings.HasPrefix(source.Ref, "runtime/artifacts/") || !digestValid(source.Digest) || !digestValid(source.SHA256) || source.Size < 0 || (source.Type != "archive" && source.Type != "package" && source.Type != "file") {
			return errors.New("EXECUTION_BUNDLE_ARTIFACT_SOURCE_INVALID")
		}
		key := artifactSourceKey(source)
		component, found := byPath[source.Ref]
		if seen[key] || !found || source.Digest != source.SHA256 || component.SHA256 != source.SHA256 || component.Size != source.Size {
			return errors.New("EXECUTION_BUNDLE_ARTIFACT_SOURCE_INVALID")
		}
		seen[key] = true
	}
	return nil
}

func artifactSourceKey(value ArtifactSource) string {
	return strings.Join([]string{value.ServiceType, value.RequirementID, value.Name, value.Version, value.OS, value.Architecture, value.Digest, value.Ref, value.SHA256, fmt.Sprint(value.Size), value.Type}, "\x00")
}

func equalArtifactSources(left, right []ArtifactSource) bool {
	if len(left) != len(right) {
		return false
	}
	for index := range left {
		if left[index] != right[index] {
			return false
		}
	}
	return true
}

func fileDigest(path string) (string, error) {
	file, err := os.Open(path)
	if err != nil {
		return "", err
	}
	defer file.Close()
	hash := sha256.New()
	if _, err = io.Copy(hash, file); err != nil {
		return "", err
	}
	return "sha256:" + hex.EncodeToString(hash.Sum(nil)), nil
}
func bytesDigest(value []byte) string {
	sum := sha256.Sum256(value)
	return "sha256:" + hex.EncodeToString(sum[:])
}
func digestValid(value string) bool {
	if !strings.HasPrefix(value, "sha256:") || len(value) != 71 {
		return false
	}
	_, err := hex.DecodeString(value[7:])
	return err == nil
}
func safeToken(value string) bool {
	if value == "" || len(value) > 64 {
		return false
	}
	for _, char := range value {
		if !(char >= 'a' && char <= 'z' || char >= 'A' && char <= 'Z' || char >= '0' && char <= '9' || char == '.' || char == '_' || char == '-') {
			return false
		}
	}
	return true
}
func safeRelative(value string) bool {
	return value != "" && filepath.ToSlash(filepath.Clean(value)) == value && !strings.HasPrefix(value, "/") && !strings.HasPrefix(value, "../") && !strings.Contains(value, "/../")
}
func contained(root, path string) bool {
	relative, err := filepath.Rel(root, path)
	return err == nil && relative != ".." && !strings.HasPrefix(relative, ".."+string(os.PathSeparator))
}
func equalComponents(left, right []Component) bool {
	if len(left) != len(right) {
		return false
	}
	for index := range left {
		if left[index] != right[index] {
			return false
		}
	}
	return true
}
