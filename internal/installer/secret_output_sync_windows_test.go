//go:build windows

package installer

import (
	"golang.org/x/sys/windows"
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
	err = publishSecretOutputDirectory(root, stage, name, "package")
	<-done
	if err != nil {
		t.Fatal(err)
	}
}
