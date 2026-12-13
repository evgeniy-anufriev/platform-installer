package desktop

import (
	"context"
	"errors"
	"os"
	"path/filepath"

	"platform-installer/internal/appconfig"
	"platform-installer/internal/coreadapter"
	"platform-installer/internal/executionbundle"
	"platform-installer/internal/executionnode"
	"platform-installer/internal/projectlifecycle"
)

type LaunchSettings struct {
	Address, User, Identity, KnownHosts, Fingerprint string
	Port                                             uint
	Bundle                                           string
}

type desktopIdentity struct{ path string }

func (i desktopIdentity) IdentityFile(string) (string, error) {
	if i.path == "" {
		return "", errors.New("EXECUTION_NODE_NOT_CONFIGURED")
	}
	return i.path, nil
}

func newConfiguredApp(settings LaunchSettings, dialogs DialogProvider, events ApplicationEventPublisher) (*App, error) {
	applicationConfig, applicationConfigErr := loadApplicationConfig()
	bundleRoot, metadata := resolveBundleRoot(settings.Bundle)
	var reader interface {
		BuildSnapshot(context.Context, string) (*coreadapter.Snapshot, error)
	} = unavailableProjectReader{}
	appOptions := []AppOption{WithDialogProvider(dialogs), WithApplicationEventPublisher(events), WithAvailableExecutionBundle(bundleRoot)}
	if executable, err := os.Executable(); err == nil {
		appOptions = append(appOptions, WithBundleCacheRoot(bundleCacheDirectory(executable)))
	}
	sources := map[string]string{}
	if metadata.Digest != "" {
		sources[projectlifecycle.DefaultCompatibilitySourceID] = bundleRoot
	}
	configuredNode := settings.Address != "" && settings.User != "" && settings.Identity != "" && settings.KnownHosts != "" && settings.Fingerprint != "" && bundleRoot != "" && settings.Port > 0 && settings.Port <= 65535
	if configuredNode {
		if metadata.Digest != "" {
			node := executionnode.Node{ID: "desktop-" + settings.Address, Address: settings.Address, User: settings.User, Port: uint16(settings.Port), CredentialRef: "runtime:ssh", HostKey: executionnode.HostKeyPolicy{State: "TRUSTED", KnownHosts: settings.KnownHosts, Fingerprint: settings.Fingerprint}}
			release := map[string]any{"bundleDigest": metadata.Digest, "coreVersion": metadata.Manifest.CoreVersion, "catalogDigest": metadata.Manifest.CatalogDigest, "planningProtocol": executionbundle.ProtocolVersion}
			transport := executionnode.OpenSSHTransport{Identity: desktopIdentity{settings.Identity}, Paths: applicationConfig.ExecutionNode}
			projectReadBinding := projectReader{transport: transport, node: node, runtimeRelease: release}
			planService := executionnode.NewExecutionService(transport, transport)
			reader = projectReadBinding
			appOptions = append(appOptions, WithTrustedExecutionNodeBinding(executionNodeBinding{node: node, reader: projectReadBinding, service: executionnode.NewService(transport), plans: planService, bundleRoot: bundleRoot}))
		}
		appOptions = append(appOptions, WithExplicitExecutionNode("desktop-"+settings.Address, settings.Address))
	}
	appOptions = append(appOptions, WithApplicationConfig(applicationConfig, applicationConfigErr))
	app := NewApp(reader, projectlifecycle.NewService(sources), appOptions...)
	if err := configureQASecretFileSelection(app); err != nil {
		return nil, err
	}
	return app, nil
}

func loadApplicationConfig() (appconfig.Config, error) {
	workingDirectory, _ := os.Getwd()
	executable, _ := os.Executable()
	path, err := appconfig.ResolveDevelopmentPath(workingDirectory, executable)
	if err != nil {
		return appconfig.Config{}, err
	}
	return appconfig.Load(path)
}

func resolveBundleRoot(explicit string) (string, executionbundle.ManifestInfo) {
	if explicit != "" {
		metadata, _ := executionbundle.InspectManifest(explicit)
		return explicit, metadata
	}
	executable, err := os.Executable()
	if err != nil {
		return "", executionbundle.ManifestInfo{}
	}
	cacheRoot := bundleCacheDirectory(executable)
	for _, root := range []string{cacheRoot, filepath.Join(filepath.Dir(cacheRoot), "bundle")} {
		if found := bundleInCache(root); found.Root != "" {
			return found.Root, found
		}
	}
	return "", executionbundle.ManifestInfo{}
}

func bundleInCache(cacheRoot string) executionbundle.ManifestInfo {
	entries, err := os.ReadDir(cacheRoot)
	if err != nil {
		return executionbundle.ManifestInfo{}
	}
	var found executionbundle.ManifestInfo
	for _, entry := range entries {
		if !entry.IsDir() || entry.Name()[0] == '.' {
			continue
		}
		candidate, err := executionbundle.InspectManifest(filepath.Join(cacheRoot, entry.Name()))
		if err != nil {
			continue
		}
		if found.Root != "" {
			return executionbundle.ManifestInfo{}
		}
		found = candidate
	}
	return found
}

func bundleCacheDirectory(executable string) string {
	return filepath.Clean(filepath.Join(filepath.Dir(executable), "..", "..", "cache"))
}
