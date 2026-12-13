//go:build windows

package installer

import (
	"errors"
	"golang.org/x/sys/windows"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestSecretOutputWindowsHeldDirectoryDurability(t *testing.T) {
	directory, err := openExportDestinationDirectory(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	defer directory.close()
	if err := syncSecretOutputDirectory(directory); err != nil {
		t.Fatalf("held directory durability barrier: %v", err)
	}
}

func TestSecretOutputPublishesAfterTemporaryWindowsFileLock(t *testing.T) {
	rootPath := t.TempDir()
	root, err := openExportDestinationDirectory(rootPath)
	if err != nil {
		t.Fatal(err)
	}
	defer root.close()
	stage, name, err := root.createStaging("package")
	if err != nil {
		t.Fatal(err)
	}
	defer stage.close()
	if err := stage.writeFile("complete", []byte("receipt")); err != nil {
		t.Fatal(err)
	}
	path, err := windows.UTF16PtrFromString(filepath.Join(rootPath, name, "complete"))
	if err != nil {
		t.Fatal(err)
	}
	lock, err := windows.CreateFile(path, windows.GENERIC_READ, windows.FILE_SHARE_READ|windows.FILE_SHARE_WRITE, nil, windows.OPEN_EXISTING, 0, 0)
	if err != nil {
		t.Fatal(err)
	}
	if err := root.publish(stage, name, "package"); err == nil {
		windows.CloseHandle(lock)
		t.Fatal("rename succeeded with a locked child")
	}
	done := make(chan struct{})
	go func() { time.Sleep(180 * time.Millisecond); windows.CloseHandle(lock); close(done) }()
	err = publishExportDirectory(root, stage, name, "package")
	<-done
	if err != nil {
		t.Fatal(err)
	}
}

func TestSecretOutputWritesDirectlyDespiteWindowsSharingViolation(t *testing.T) {
	root := t.TempDir()
	packageID := repeatHex('a', 32)
	packageDir := filepath.Join(root, "secrets", "vault-ha", packageID)
	var lock windows.Handle
	defer func() {
		if lock != 0 {
			_ = windows.CloseHandle(lock)
		}
	}()
	receipt, err := publishSecretOutputFiles(root, "project-test", "vault-ha", packageID, "installer-1234", 1, "sha256:"+repeatHex('b', 64), []byte("encrypted-admin"), []byte("encrypted-shares"), func(stage string) error {
		if stage != "publish" {
			return nil
		}
		if _, err := os.Stat(filepath.Join(packageDir, "complete")); !os.IsNotExist(err) {
			return errors.New("receipt appeared before publication")
		}
		var err error
		lock, err = openWindowsFileWithoutDeleteSharing(filepath.Join(packageDir, "admin-token.age"))
		return err
	})
	if err != nil || lock == 0 || receipt.Directory != packageDir || receipt.ReceiptID == "" {
		t.Fatalf("expected a complete package with an open child: %v", err)
	}
}
