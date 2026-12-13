package appconfig

import "testing"

func TestExecutionNodePaths(t *testing.T) {
	base := "schemaVersion: 3\nserverTypes: [{id: infra, displayName: Infra}]\n" + priorityConfig
	for fields, want := range map[string]ExecutionNodePaths{
		"":                                     {"/var/tmp", "/var/lib/platform-installer"},
		"executionNode: {temporaryRoot: /tmp}": {"/tmp", "/var/lib/platform-installer"},
		"executionNode: {temporaryRoot: /data/tmp, dataRoot: /data/installer}": {"/data/tmp", "/data/installer"},
	} {
		cfg, err := Load(writeConfig(t, base+fields))
		if err != nil || cfg.ExecutionNode.Effective() != want {
			t.Fatalf("%q: %v %v", fields, cfg.ExecutionNode, err)
		}
	}
	for _, bad := range []string{"/", "tmp", "/data/../tmp", "/tmp/", "/a//b", "/data/a b", "/data/$(id)", "/var/tmp", "/var/tmp/files", "/var"} {
		_, err := Load(writeConfig(t, base+"executionNode: {dataRoot: '"+bad+"'}"))
		if errorCode(t, err) != "APPLICATION_CONFIG_EXECUTION_PATH_INVALID" {
			t.Fatalf("%q: %v", bad, err)
		}
	}
}
