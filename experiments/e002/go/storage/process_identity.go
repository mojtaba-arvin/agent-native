package storage

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"strconv"
	"strings"
)

// ExecutionProcessIdentity binds one execution generation to the exact worker
// process that claimed it. A missing in-memory handle is never sufficient
// evidence that this process has terminated.
type ExecutionProcessIdentity struct {
	HostID               string `json:"host_id"`
	BootID               string `json:"boot_id"`
	PIDNamespace         string `json:"pid_namespace"`
	PID                  int64  `json:"pid"`
	ProcessStartToken    string `json:"process_start_token"`
}

type TerminationProof struct {
	SchemaVersion      int                     `json:"schema_version"`
	ProofType          string                  `json:"proof_type"`
	TenantID           string                  `json:"tenant_id"`
	JobID              string                  `json:"job_id"`
	ExecutionGeneration int64                  `json:"execution_generation"`
	Identity           ExecutionProcessIdentity `json:"identity"`
	Observer           ExecutionProcessIdentity `json:"observer"`
	ObservedAt         int64                   `json:"observed_at"`
	SHA256             string                  `json:"sha256"`
}

type terminationProofDigest struct {
	SchemaVersion       int                     `json:"schema_version"`
	ProofType           string                  `json:"proof_type"`
	TenantID            string                  `json:"tenant_id"`
	JobID               string                  `json:"job_id"`
	ExecutionGeneration int64                   `json:"execution_generation"`
	Identity            ExecutionProcessIdentity `json:"identity"`
	Observer            ExecutionProcessIdentity `json:"observer"`
	ObservedAt          int64                   `json:"observed_at"`
}

// CurrentExecutionProcessIdentity is intentionally Linux-specific. If the
// host/process identity cannot be read, callers must fail closed rather than
// claim work without a reaper-verifiable identity.
func CurrentExecutionProcessIdentity() (ExecutionProcessIdentity, error) {
	hostBytes, err := os.ReadFile("/etc/machine-id")
	if err != nil {
		return ExecutionProcessIdentity{}, fmt.Errorf("process_identity_host: %w", err)
	}
	bootBytes, err := os.ReadFile("/proc/sys/kernel/random/boot_id")
	if err != nil {
		return ExecutionProcessIdentity{}, fmt.Errorf("process_identity_boot: %w", err)
	}
	pid := int64(os.Getpid())
	namespace, err := os.Readlink(fmt.Sprintf("/proc/%d/ns/pid", pid))
	if err != nil {
		return ExecutionProcessIdentity{}, fmt.Errorf("process_identity_namespace: %w", err)
	}
	startToken, err := readProcessStartToken(pid)
	if err != nil {
		return ExecutionProcessIdentity{}, fmt.Errorf("process_identity_start: %w", err)
	}
	identity := ExecutionProcessIdentity{
		HostID: strings.TrimSpace(string(hostBytes)),
		BootID: strings.TrimSpace(string(bootBytes)),
		PIDNamespace: namespace,
		PID: pid,
		ProcessStartToken: startToken,
	}
	if identity.HostID == "" || identity.BootID == "" || identity.PIDNamespace == "" || identity.PID < 1 || identity.ProcessStartToken == "" {
		return ExecutionProcessIdentity{}, errors.New("process_identity_incomplete")
	}
	return identity, nil
}

func readProcessStartToken(pid int64) (string, error) {
	if pid < 1 {
		return "", errors.New("process_pid_invalid")
	}
	data, err := os.ReadFile(fmt.Sprintf("/proc/%d/stat", pid))
	if err != nil {
		return "", err
	}
	// The comm field is parenthesized and may contain spaces or parentheses.
	closeParen := strings.LastIndex(string(data), ")")
	if closeParen < 0 || closeParen+1 >= len(data) {
		return "", errors.New("process_stat_malformed")
	}
	fields := strings.Fields(string(data[closeParen+1:]))
	// After comm, fields[0] is proc stat field 3 (state); starttime is field 22.
	if len(fields) <= 19 {
		return "", errors.New("process_start_token_missing")
	}
	if _, err := strconv.ParseUint(fields[19], 10, 64); err != nil {
		return "", errors.New("process_start_token_invalid")
	}
	return fields[19], nil
}

// ProveTermination succeeds only when the observer is on the same machine and
// can prove the recorded process identity is absent, its PID has been reused,
// or the host has rebooted. Different hosts/namespaces and live matching
// processes are deliberately not proof.
func (identity ExecutionProcessIdentity) ProveTermination(
	tenantID, jobID string,
	executionGeneration int64,
	observer ExecutionProcessIdentity,
	observedAt int64,
) (*TerminationProof, bool, error) {
	if tenantID == "" || jobID == "" || executionGeneration < 1 || observedAt < 1 ||
		identity.HostID == "" || identity.BootID == "" || identity.PIDNamespace == "" ||
		identity.PID < 1 || identity.ProcessStartToken == "" {
		return nil, false, errors.New("termination_identity_invalid")
	}
	if observer.HostID != identity.HostID {
		return nil, false, nil
	}
	proofType := ""
	if observer.BootID != identity.BootID {
		proofType = "host_rebooted"
	} else {
		if observer.PIDNamespace != identity.PIDNamespace {
			return nil, false, nil
		}
		actual, err := readProcessStartToken(identity.PID)
		if errors.Is(err, os.ErrNotExist) {
			proofType = "process_absent"
		} else if err != nil {
			return nil, false, nil
		} else if actual != identity.ProcessStartToken {
			proofType = "pid_reused"
		} else {
			return nil, false, nil
		}
	}
	unsigned := terminationProofDigest{
		SchemaVersion: 1, ProofType: proofType, TenantID: tenantID, JobID: jobID,
		ExecutionGeneration: executionGeneration, Identity: identity, Observer: observer, ObservedAt: observedAt,
	}
	encoded, err := json.Marshal(unsigned)
	if err != nil {
		return nil, false, err
	}
	sum := sha256.Sum256(encoded)
	return &TerminationProof{
		SchemaVersion: unsigned.SchemaVersion, ProofType: proofType, TenantID: tenantID, JobID: jobID,
		ExecutionGeneration: executionGeneration, Identity: identity, Observer: observer,
		ObservedAt: observedAt, SHA256: hex.EncodeToString(sum[:]),
	}, true, nil
}

// ValidateTerminationProof binds the proof to the durable identity recorded
// for the exact job execution. It does not accept a lease timeout or a missing
// local handle as a substitute.
func ValidateTerminationProof(proof *TerminationProof, stored ExecutionProcessIdentity, tenantID, jobID string, executionGeneration int64) error {
	if proof == nil || proof.SchemaVersion != 1 || proof.TenantID != tenantID || proof.JobID != jobID ||
		proof.ExecutionGeneration != executionGeneration || proof.Identity != stored || proof.ObservedAt < 1 {
		return invalid("termination_proof_identity_mismatch")
	}
	if proof.Observer.HostID != stored.HostID {
		return invalid("termination_proof_host_mismatch")
	}
	switch proof.ProofType {
	case "host_rebooted":
		if proof.Observer.BootID == stored.BootID {
			return invalid("termination_proof_boot_mismatch")
		}
	case "process_absent", "pid_reused":
		if proof.Observer.BootID != stored.BootID || proof.Observer.PIDNamespace != stored.PIDNamespace {
			return invalid("termination_proof_namespace_mismatch")
		}
	default:
		return invalid("termination_proof_type_invalid")
	}
	unsigned := terminationProofDigest{
		SchemaVersion: proof.SchemaVersion, ProofType: proof.ProofType, TenantID: proof.TenantID,
		JobID: proof.JobID, ExecutionGeneration: proof.ExecutionGeneration,
		Identity: proof.Identity, Observer: proof.Observer, ObservedAt: proof.ObservedAt,
	}
	encoded, err := json.Marshal(unsigned)
	if err != nil {
		return invalid("termination_proof_encoding_invalid")
	}
	sum := sha256.Sum256(encoded)
	if hex.EncodeToString(sum[:]) != proof.SHA256 {
		return invalid("termination_proof_digest_invalid")
	}
	return nil
}
