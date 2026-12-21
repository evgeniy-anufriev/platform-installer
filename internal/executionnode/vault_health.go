package executionnode

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"sort"
	"strings"
	"time"
)

type vaultHealthTarget struct {
	Endpoint string `json:"endpoint"`
	CAPEM    string `json:"caPem"`
}

func checkProjectVaultHealth(ctx context.Context, raw any) string {
	encoded, err := json.Marshal(raw)
	if err != nil || len(encoded) > 1024*1024 {
		return "UNKNOWN"
	}
	var providers map[string][]vaultHealthTarget
	if json.Unmarshal(encoded, &providers) != nil || len(providers) == 0 || len(providers) > 16 {
		return "UNKNOWN"
	}
	ctx, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()

	names := make([]string, 0, len(providers))
	for name := range providers {
		names = append(names, name)
	}
	sort.Strings(names)
	status := "CONNECTED"
	for _, name := range names {
		targets := providers[name]
		if len(targets) == 0 || len(targets) > 16 {
			status = "UNKNOWN"
			continue
		}
		providerStatus := "UNKNOWN"
		for _, target := range targets {
			if ctx.Err() != nil {
				break
			}
			endpointStatus := vaultEndpointHealth(ctx, target)
			if endpointStatus == "CONNECTED" {
				providerStatus = endpointStatus
				break
			}
			if endpointStatus == "ERROR" {
				providerStatus = endpointStatus
			}
		}
		if providerStatus == "ERROR" {
			return providerStatus
		}
		if providerStatus == "UNKNOWN" {
			status = providerStatus
		}
	}
	return status
}

func vaultEndpointHealth(ctx context.Context, target vaultHealthTarget) string {
	endpoint, err := vaultHTTPSOrigin(target.Endpoint)
	if err != nil || len(target.CAPEM) > 32768 {
		return "UNKNOWN"
	}
	client, err := vaultHTTPClient([]byte(target.CAPEM), 1500*time.Millisecond)
	if err != nil {
		return "UNKNOWN"
	}
	defer client.CloseIdleConnections()
	request, err := http.NewRequestWithContext(ctx, http.MethodGet,
		strings.TrimSuffix(endpoint.String(), "/")+"/v1/sys/health", nil)
	if err != nil {
		return "UNKNOWN"
	}
	response, err := client.Do(request)
	if err != nil {
		return "UNKNOWN"
	}
	defer response.Body.Close()
	var health struct {
		Initialized *bool `json:"initialized"`
		Sealed      *bool `json:"sealed"`
		Standby     *bool `json:"standby"`
	}
	if response.StatusCode != http.StatusOK && response.StatusCode != http.StatusServiceUnavailable {
		return "UNKNOWN"
	}
	if json.NewDecoder(io.LimitReader(response.Body, 8192)).Decode(&health) != nil ||
		health.Initialized == nil || !*health.Initialized || health.Sealed == nil {
		return "UNKNOWN"
	}
	if *health.Sealed {
		return "ERROR"
	}
	if response.StatusCode == http.StatusOK && health.Standby != nil && !*health.Standby {
		return "CONNECTED"
	}
	return "UNKNOWN"
}
