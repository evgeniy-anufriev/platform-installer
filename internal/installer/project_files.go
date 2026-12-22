package installer

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"sort"
	"strings"
)

const (
	desiredDocument   = "inventory/group_vars/all/platform-installer.yml"
	generatedDocument = "inventory/group_vars/all/platform-state.yml"
)

// Keep the shared directory guard independent of its callers. Only project
// reads translate these reasons into project-specific findings.
type unsupportedRoot string

func (unsupportedRoot) Error() string { return "unsafe export root" }

const (
	rootVolume  unsupportedRoot = "PROJECT_ROOT_VOLUME"
	rootNetwork unsupportedRoot = "PROJECT_ROOT_NETWORK"
	rootDevice  unsupportedRoot = "PROJECT_ROOT_DEVICE_PATH"
	rootInvalid unsupportedRoot = "PROJECT_ROOT_INVALID"
)

// ProjectRootMessage supplies the same guidance for open, draft and save.
func ProjectRootMessage(code string) string {
	switch unsupportedRoot(code) {
	case rootVolume:
		return "Выбран корень диска или файловой системы. Выберите отдельную папку проекта, в которой лежит project.yml."
	case rootNetwork:
		return "Сетевой путь к проекту не поддерживается. Скопируйте папку проекта на локальный диск и откройте папку с файлом project.yml."
	case rootDevice:
		return `Выбран служебный путь Windows. Откройте папку проекта по обычному пути без префикса, например C:\Projects\MyProject.`
	case rootInvalid:
		return "Не удалось определить путь к проекту. Выберите папку с файлом project.yml по полному локальному пути."
	}
	return ""
}

type projectDocument struct {
	LogicalPath string
	Digest      string
}

func digestBytes(content []byte) string {
	sum := sha256.Sum256(content)
	return "sha256:" + hex.EncodeToString(sum[:])
}

func cleanRoot(root string) (string, error) {
	absolute, err := filepath.Abs(root)
	if err != nil {
		return "", err
	}
	absolute = filepath.Clean(absolute)
	if err := assertSafeExistingAncestors(absolute); err != nil {
		return "", err
	}
	info, err := os.Lstat(absolute)
	if err != nil || !info.IsDir() || pathEntryUnsafe(info) {
		return "", blocked("PROJECT_PATH_INVALID", "Project root is not a directory", "projectRoot")
	}
	return absolute, nil
}

func assertSafeExistingAncestors(path string) error {
	for current := filepath.Clean(path); ; current = filepath.Dir(current) {
		info, err := os.Lstat(current)
		if err != nil {
			return blocked("PROJECT_PATH_INVALID", "Project path cannot be inspected", "projectRoot")
		}
		if pathEntryUnsafe(info) {
			return blocked("PATH_UNSAFE", "Project path contains a symlink or reparse point", "projectRoot")
		}
		parent := filepath.Dir(current)
		if parent == current {
			return nil
		}
	}
}

func logicalPath(path string) string { return filepath.ToSlash(path) }

func safeProjectPath(root, logical string, allowMissing bool) (string, error) {
	if logical == "" || filepath.IsAbs(logical) || filepath.VolumeName(logical) != "" {
		return "", blocked("PATH_UNSAFE", "Managed document path is unsafe", "document.logicalPath")
	}
	clean := filepath.Clean(filepath.FromSlash(logical))
	if clean == "." || clean == ".." || strings.HasPrefix(clean, ".."+string(filepath.Separator)) {
		return "", blocked("PATH_UNSAFE", "Managed document path escapes the project", "document.logicalPath")
	}
	path := filepath.Join(root, clean)
	relative, err := filepath.Rel(root, path)
	if err != nil || relative == ".." || strings.HasPrefix(relative, ".."+string(filepath.Separator)) {
		return "", blocked("PATH_UNSAFE", "Managed document path escapes the project", "document.logicalPath")
	}
	current := root
	parts := strings.Split(filepath.ToSlash(clean), "/")
	for index, part := range parts {
		current = filepath.Join(current, part)
		info, statErr := os.Lstat(current)
		if statErr != nil {
			if os.IsNotExist(statErr) && allowMissing {
				break
			}
			return "", blocked("WRITE_OWNERSHIP_REQUIRED", "Installer-owned document does not exist", "document")
		}
		if pathEntryUnsafe(info) {
			return "", blocked("PATH_UNSAFE", "Managed document path contains a symlink or reparse point", "document.logicalPath")
		}
		if index < len(parts)-1 && !info.IsDir() {
			return "", blocked("PATH_UNSAFE", "Managed document parent is not a directory", "document.logicalPath")
		}
	}
	return path, nil
}

func collectProjectDocuments(root string) ([]projectDocument, string, error) {
	return collectRevisionDocuments(root, false)
}

func collectRevisionDocuments(root string, reusePreviewAssets bool) ([]projectDocument, string, error) {
	candidates := []string{"project.yml", "ansible.cfg", "inventory/hosts.yml"}
	packageDocuments, err := observeApplicationPackageDocuments(root, true, reusePreviewAssets)
	if err != nil {
		return nil, "", err
	}
	packageDigests := map[string]string{}
	for _, record := range packageDocuments {
		candidates = append(candidates, record.LogicalPath)
		packageDigests[record.LogicalPath] = record.Digest
	}
	for _, directory := range []string{"inventory/group_vars", "inventory/host_vars"} {
		base := filepath.Join(root, filepath.FromSlash(directory))
		if _, err := os.Stat(base); os.IsNotExist(err) {
			continue
		}
		err := filepath.WalkDir(base, func(path string, entry os.DirEntry, walkErr error) error {
			if walkErr != nil {
				return walkErr
			}
			if entry.Type()&os.ModeSymlink != 0 {
				return blocked("PATH_UNSAFE", "Canonical project documents must not contain symlinks", "project")
			}
			if entry.IsDir() {
				return nil
			}
			extension := strings.ToLower(filepath.Ext(entry.Name()))
			if extension != ".yml" && extension != ".yaml" && extension != ".json" {
				return nil
			}
			relative, err := filepath.Rel(root, path)
			if err != nil {
				return err
			}
			candidates = append(candidates, logicalPath(relative))
			return nil
		})
		if err != nil {
			return nil, "", err
		}
	}
	sort.Strings(candidates)
	seen := make(map[string]bool)
	documents := make([]projectDocument, 0, len(candidates))
	var revisionInput []byte
	for _, logical := range candidates {
		if seen[logical] {
			continue
		}
		seen[logical] = true
		path, err := safeProjectPath(root, logical, true)
		if err != nil {
			return nil, "", err
		}
		digest, packageFile := packageDigests[logical]
		if !packageFile {
			var content []byte
			content, err = os.ReadFile(path)
			if err == nil {
				digest = digestBytes(content)
			}
		} else {
			err = nil
		}
		if os.IsNotExist(err) {
			continue
		}
		if err != nil {
			return nil, "", err
		}
		documents = append(documents, projectDocument{LogicalPath: logical, Digest: digest})
		if logical != generatedDocument {
			revisionInput = appendRevisionDocument(revisionInput, logical, digest)
		}
	}
	return documents, digestBytes(revisionInput), nil
}

// ProjectRevision returns the canonical raw-byte revision used to bind an edit
// session. It does not parse or mutate project content.
func ProjectRevision(root string) (string, error) {
	return projectRevision(root, false)
}

// PreviewProjectRevision can reuse asset digests for an unchanged open file.
// Plans, writes, and execution still use ProjectRevision's fresh content read.
func PreviewProjectRevision(root string) (string, error) {
	return projectRevision(root, true)
}

// PreviewProjectRevisions binds a read-only transport projection to the saved
// project. Both revisions use the same observed document digests.
func PreviewProjectRevisions(root string, omitted map[string]bool) (full, projected string, err error) {
	clean, err := cleanRoot(root)
	if err != nil {
		return "", "", err
	}
	documents, full, err := collectRevisionDocuments(clean, true)
	if err != nil {
		return "", "", err
	}
	var input []byte
	for _, document := range documents {
		if document.LogicalPath != generatedDocument && !omitted[document.LogicalPath] {
			input = appendRevisionDocument(input, document.LogicalPath, document.Digest)
		}
	}
	return full, digestBytes(input), nil
}

func appendRevisionDocument(input []byte, logical, digest string) []byte {
	input = append(input, logical...)
	input = append(input, 0)
	input = append(input, digest...)
	return append(input, 0)
}

func projectRevision(root string, reusePreviewAssets bool) (string, error) {
	clean, err := cleanRoot(root)
	if err != nil {
		return "", err
	}
	_, revision, err := collectRevisionDocuments(clean, reusePreviewAssets)
	return revision, err
}

func managedHostDocument(hostID string) string {
	return "inventory/host_vars/" + hostID + "/platform-installer.yml"
}

func discoverOwnedPaths(root string) ([]string, error) {
	paths := []string{"ansible.cfg", "inventory/hosts.yml", desiredDocument}
	hostRoot := filepath.Join(root, "inventory", "host_vars")
	entries, err := os.ReadDir(hostRoot)
	if err != nil && !os.IsNotExist(err) {
		return nil, err
	}
	for _, entry := range entries {
		if entry.IsDir() {
			paths = append(paths, managedHostDocument(entry.Name()))
		}
	}
	owned := make([]string, 0, len(paths))
	for _, logical := range paths {
		path, err := safeProjectPath(root, logical, true)
		if err != nil {
			return nil, err
		}
		content, err := os.ReadFile(path)
		if os.IsNotExist(err) {
			continue
		}
		if err != nil {
			return nil, err
		}
		ownedHeader := managedHeader
		if logical == "ansible.cfg" {
			ownedHeader = managedConfigHeader
		}
		if strings.HasPrefix(string(content), string(ownedHeader)) {
			owned = append(owned, logical)
		}
	}
	sort.Strings(owned)
	return owned, nil
}

func copyProject(source string) (string, func(), error) {
	parent, err := os.MkdirTemp("", "platform-installer-stage-")
	if err != nil {
		return "", nil, err
	}
	cleanup := func() { _ = os.RemoveAll(parent) }
	destination := filepath.Join(parent, "project")
	err = filepath.WalkDir(source, func(path string, entry os.DirEntry, walkErr error) error {
		if walkErr != nil {
			return walkErr
		}
		relative, err := filepath.Rel(source, path)
		if err != nil {
			return err
		}
		if relative == "secrets" {
			if entry.IsDir() {
				return filepath.SkipDir
			}
			return nil
		}
		if relative == ".git" || relative == ".runtime" {
			return filepath.SkipDir
		}
		info, infoErr := entry.Info()
		if infoErr != nil {
			return infoErr
		}
		if pathEntryUnsafe(info) {
			return blocked("PATH_UNSAFE", "Staged projects must not contain symlinks", "project")
		}
		target := filepath.Join(destination, relative)
		if entry.IsDir() {
			return os.MkdirAll(target, 0o755)
		}
		input, err := os.Open(path)
		if err != nil {
			return err
		}
		defer input.Close()
		output, err := os.OpenFile(target, os.O_CREATE|os.O_EXCL|os.O_WRONLY, info.Mode().Perm())
		if err != nil {
			return err
		}
		_, copyErr := io.Copy(output, input)
		closeErr := output.Close()
		if copyErr != nil {
			return copyErr
		}
		return closeErr
	})
	if err != nil {
		cleanup()
		return "", nil, fmt.Errorf("stage project: %w", err)
	}
	return destination, cleanup, nil
}
