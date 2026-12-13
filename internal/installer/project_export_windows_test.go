//go:build windows

package installer

import (
	"errors"
	"os"
	"path/filepath"
	"testing"

	"golang.org/x/sys/windows"
)

func TestProjectExportRejectsWindowsJunctionSource(t *testing.T) {
	parent, source, destination := t.TempDir(), t.TempDir(), t.TempDir()
	if err := os.WriteFile(filepath.Join(source, "project.yml"), []byte("apiVersion: platform.installer/v2alpha1\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	junction := filepath.Join(parent, "source")
	makeJunction(t, junction, source)
	if _, _, err := PlanProjectExport(junction, destination, "portable-copy"); err == nil || err.Error() != "EXPORT_SOURCE_UNSAFE" {
		t.Fatalf("junction source err=%v", err)
	}
}

func TestProjectExportFailureRetainsPartialWindowsExport(t *testing.T) {
	source, destination := t.TempDir(), t.TempDir()
	writeExportFixture(t, source, "project.yml", "apiVersion: platform.installer/v2alpha1\n")
	export, plan, err := PlanProjectExport(source, destination, "portable-copy")
	if err != nil {
		t.Fatal(err)
	}
	export.writeObservation = func(staging *exportDirectory, observation exportObservation) error {
		child, err := staging.createDirectory("inventory")
		if err != nil {
			return err
		}
		defer child.close()
		if err := child.writeFile("hosts.yml", []byte("all: {}\n")); err != nil {
			return err
		}
		return errors.New("injected write failure after nested directory")
	}
	result := export.Commit(plan.PlanDigest)
	if result.ErrorCode != "EXPORT_PARTIAL_RETAINED" {
		t.Fatalf("result=%#v", result)
	}
	if _, err := os.Stat(filepath.Join(destination, "portable-copy", "inventory", "hosts.yml")); err != nil {
		t.Fatalf("partial export missing: %v", err)
	}
}

func TestProjectExportFailureRetainsWindowsJunctionWithoutDeletingTarget(t *testing.T) {
	source, destination, outside := t.TempDir(), t.TempDir(), t.TempDir()
	writeExportFixture(t, source, "project.yml", "apiVersion: platform.installer/v2alpha1\n")
	marker := filepath.Join(outside, "marker")
	if err := os.WriteFile(marker, []byte("preserved"), 0600); err != nil {
		t.Fatal(err)
	}
	export, plan, err := PlanProjectExport(source, destination, "portable-copy")
	if err != nil {
		t.Fatal(err)
	}
	export.writeObservation = func(*exportDirectory, exportObservation) error {
		entries, err := export.destination.entries()
		if err != nil || len(entries) != 1 {
			t.Fatalf("staging entries=%v err=%v", entries, err)
		}
		makeJunction(t, filepath.Join(destination, entries[0].name, "external"), outside)
		return errors.New("injected write failure with junction")
	}
	result := export.Commit(plan.PlanDigest)
	if result.ErrorCode != "EXPORT_PARTIAL_RETAINED" {
		t.Fatalf("result=%#v", result)
	}
	content, err := os.ReadFile(marker)
	if err != nil || string(content) != "preserved" {
		t.Fatalf("outside target changed: %v", err)
	}
	if _, err := os.Stat(filepath.Join(destination, "portable-copy", "external")); err != nil {
		t.Fatalf("failed export did not preserve the partial directory: %v", err)
	}
}

func TestProjectExportWritesDirectlyDespiteWindowsSharingViolation(t *testing.T) {
	source, destination := t.TempDir(), t.TempDir()
	writeExportFixture(t, source, "project.yml", "apiVersion: platform.installer/project/v1alpha1\n")
	export, plan, err := PlanProjectExport(source, destination, "portable-copy")
	if err != nil {
		t.Fatal(err)
	}
	defer export.Close()
	var lock windows.Handle
	defer func() {
		if lock != 0 {
			_ = windows.CloseHandle(lock)
		}
	}()
	export.writeObservation = func(directory *exportDirectory, output exportObservation) error {
		if err := writeExportObservation(directory, output); err != nil {
			return err
		}
		lock, err = openWindowsFileWithoutDeleteSharing(filepath.Join(destination, "portable-copy", "project.yml"))
		return err
	}
	result := export.Commit(plan.PlanDigest)
	if lock == 0 || result.Status != "EXPORTED" {
		t.Fatalf("result=%#v", result)
	}
}

func openWindowsFileWithoutDeleteSharing(path string) (windows.Handle, error) {
	fileName, err := windows.UTF16PtrFromString(path)
	if err != nil {
		return 0, err
	}
	return windows.CreateFile(fileName, windows.GENERIC_READ, windows.FILE_SHARE_READ|windows.FILE_SHARE_WRITE, nil, windows.OPEN_EXISTING, 0, 0)
}
