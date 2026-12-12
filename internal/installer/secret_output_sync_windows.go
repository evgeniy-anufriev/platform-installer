//go:build windows

package installer

import (
	"errors"
	"time"
	"unsafe"

	"golang.org/x/sys/windows"
)

var secretOutputFlush = windows.NewLazySystemDLL("ntdll.dll").NewProc("NtFlushBuffersFileEx")

// Fail closed if the filesystem cannot durably flush the held directory.
func syncSecretOutputDirectory(directory *exportDirectory) error {
	if err := secretOutputFlush.Find(); err != nil {
		return err
	}
	var status windows.IO_STATUS_BLOCK
	result, _, _ := secretOutputFlush.Call(uintptr(directory.handle), 0, 0, 0, uintptr(unsafe.Pointer(&status)))
	if int32(result) < 0 {
		return windows.NTStatus(result)
	}
	return nil
}

func openSecretOutputDirectory(parent *exportDirectory, parts []string) (*exportDirectory, error) {
	return parent.openDirectoryWithAccess(parts, windows.FILE_GENERIC_READ|windows.FILE_GENERIC_WRITE|windows.DELETE)
}

func publishSecretOutputDirectory(parent, staging *exportDirectory, stagingName, name string) error {
	deadline := time.Now().Add(2 * time.Second)
	for {
		err := parent.publish(staging, stagingName, name)
		if (!errors.Is(err, windows.STATUS_SHARING_VIOLATION) && !errors.Is(err, windows.STATUS_ACCESS_DENIED)) || !time.Now().Before(deadline) {
			return err
		}
		time.Sleep(50 * time.Millisecond)
	}
}
