package storage

import (
	"fmt"
	"os"
	"strconv"
	"strings"
)

// ProcessIdentity binds a claimed execution to one OS process incarnation.
// It is evidence input for the trusted reaper, not by itself proof of exit.
type ProcessIdentity struct {
	HostID          string
	PIDNamespaceID  string
	BootID          string
	PID             int
	StartToken      string
}

func CurrentProcessIdentity() (ProcessIdentity, error) {
	// An operator-provided host ID is required to prove a reboot. The
	// runtime-derived fallback is useful for same-boot namespace checks but
	// is not trusted across boot changes because container images can clone IDs.
	hostID := ""
	if configured := strings.TrimSpace(os.Getenv("AGENT_NATIVE_REAPER_HOST_ID")); configured != "" {
		if len(configured) < 16 {
			return ProcessIdentity{}, fmt.Errorf("process_identity_configured_host_invalid")
		}
		hostID = "operator:" + configured
	} else {
		hostName, err := os.Hostname()
		if err != nil || strings.TrimSpace(hostName) == "" {
			return ProcessIdentity{}, fmt.Errorf("process_identity_host_invalid")
		}
		machineID := ""
		if host, readErr := os.ReadFile("/etc/machine-id"); readErr == nil {
			machineID = strings.TrimSpace(string(host))
		}
		if len(machineID) >= 16 {
			hostID = "runtime:" + machineID + ":" + strings.TrimSpace(hostName)
		} else {
			// Minimal containers may not ship machine-id. Hostname, boot ID,
			// and PID namespace still bind same-boot process checks.
			hostID = "runtime-hostname:" + strings.TrimSpace(hostName)
		}
	}
	boot, err := os.ReadFile("/proc/sys/kernel/random/boot_id")
	if err != nil {
		return ProcessIdentity{}, fmt.Errorf("process_identity_boot_unavailable")
	}
	bootID := strings.TrimSpace(string(boot))
	if bootID == "" {
		return ProcessIdentity{}, fmt.Errorf("process_identity_boot_invalid")
	}
	namespace, err := os.Readlink("/proc/self/ns/pid")
	if err != nil || !strings.HasPrefix(namespace, "pid:[") || !strings.HasSuffix(namespace, "]") {
		return ProcessIdentity{}, fmt.Errorf("process_identity_namespace_unavailable")
	}
	stat, err := os.ReadFile("/proc/self/stat")
	if err != nil {
		return ProcessIdentity{}, fmt.Errorf("process_identity_stat_unavailable")
	}
	startToken, _, err := parseProcStat(string(stat))
	if err != nil {
		return ProcessIdentity{}, err
	}
	return ProcessIdentity{HostID: hostID, PIDNamespaceID: namespace, BootID: bootID, PID: os.Getpid(), StartToken: startToken}, nil
}

// parseProcStat handles a comm field containing spaces or closing parentheses.
// Linux field 22 (starttime) is field 20 after the final ')' delimiter.
func parseProcStat(stat string) (string, byte, error) {
	end := strings.LastIndexByte(stat, ')')
	if end < 0 || end+2 >= len(stat) {
		return "", 0, fmt.Errorf("process_identity_stat_invalid")
	}
	fields := strings.Fields(stat[end+1:])
	if len(fields) <= 19 || len(fields[0]) != 1 {
		return "", 0, fmt.Errorf("process_identity_stat_invalid")
	}
	if _, err := strconv.ParseUint(fields[19], 10, 64); err != nil {
		return "", 0, fmt.Errorf("process_identity_start_token_invalid")
	}
	return fields[19], fields[0][0], nil
}


type TerminationObservation string

const (
	ProcessStillLive TerminationObservation = "process_live"
	ProcessAbsent TerminationObservation = "process_absent"
	ProcessPIDReused TerminationObservation = "pid_reused"
	ProcessHostRebooted TerminationObservation = "host_rebooted"
)

// InspectProcessIncarnation is fail-closed. It accepts only the same machine
// and PID namespace, except that a changed boot ID on the same machine proves
// the pre-reboot process incarnation cannot still exist.
func InspectProcessIncarnation(procRoot string, expected, observer ProcessIdentity) (TerminationObservation, error) {
	if expected.HostID == "" || expected.PIDNamespaceID == "" || expected.BootID == "" || expected.PID < 1 || expected.PID > 4_194_304 || expected.StartToken == "" {
		return "", fmt.Errorf("process_identity_expected_invalid")
	}
	if observer.HostID == "" || observer.PIDNamespaceID == "" || observer.BootID == "" {
		return "", fmt.Errorf("process_identity_observer_invalid")
	}
	if expected.HostID != observer.HostID {
		return "", fmt.Errorf("process_identity_host_mismatch")
	}
	if expected.BootID != observer.BootID {
		if !strings.HasPrefix(expected.HostID, "operator:") {
			return "", fmt.Errorf("process_identity_reboot_requires_operator_host_id")
		}
		return ProcessHostRebooted, nil
	}
	if expected.PIDNamespaceID != observer.PIDNamespaceID {
		return "", fmt.Errorf("process_identity_namespace_mismatch")
	}
	stat, err := os.ReadFile(fmt.Sprintf("%s/%d/stat", strings.TrimRight(procRoot, "/"), expected.PID))
	if os.IsNotExist(err) {
		return ProcessAbsent, nil
	}
	if err != nil {
		return "", fmt.Errorf("process_identity_probe_unavailable")
	}
	startToken, state, err := parseProcStat(string(stat))
	if err != nil {
		return "", err
	}
	if startToken != expected.StartToken {
		return ProcessPIDReused, nil
	}
	if state == 'Z' || state == 'X' {
		return ProcessAbsent, nil
	}
	return ProcessStillLive, nil
}
