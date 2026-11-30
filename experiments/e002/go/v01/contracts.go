// Package v01 defines the Go-side interface boundary for the future v0.1
// control-plane implementation.
//
// This package is a declaration-only scaffold. It contains no runtime,
// transport, identity, authorization, handler, or persistence implementation.
package v01

import "encoding/json"

type AuthzDecision string

const (
	AuthzNotEvaluated AuthzDecision = "not_evaluated"
	AuthzAllow        AuthzDecision = "allow"
	AuthzDeny         AuthzDecision = "deny"
	AuthzError        AuthzDecision = "error"
)

type ValidationResult string

const (
	ValidationSkipped ValidationResult = "skipped"
	ValidationPass    ValidationResult = "pass"
	ValidationFail    ValidationResult = "fail"
)

type AdmissionOutcome string

const (
	AdmissionAdmitted           AdmissionOutcome = "admitted"
	AdmissionRejectedParse      AdmissionOutcome = "rejected_parse"
	AdmissionRejectedPrincipal AdmissionOutcome = "rejected_principal"
	AdmissionRejectedAuthz      AdmissionOutcome = "rejected_authz"
	AdmissionRejectedValidation AdmissionOutcome = "rejected_validation"
)

type ExecutionOutcome string

const (
	ExecutionNotExecuted ExecutionOutcome = "not_executed"
	ExecutionCompleted   ExecutionOutcome = "completed"
	ExecutionFailed      ExecutionOutcome = "failed"
)

type RequestState struct {
	RequestID        string           \`json:"request_id"\`
	PrincipalID      *string          \`json:"principal_id"\`
	TenantID         *string          \`json:"tenant_id"\`
	Route            *string          \`json:"route"\`
	Method           *string          \`json:"method"\`
	AuthzDecision    AuthzDecision    \`json:"authz_decision"\`
	ValidationResult ValidationResult \`json:"validation_result"\`
	AdmissionOutcome AdmissionOutcome \`json:"admission_outcome"\`
	ExecutionOutcome ExecutionOutcome \`json:"execution_outcome"\`
	AuditWrittenAt   *string          \`json:"audit_written_at"\`
}

type RawRequest struct {
	Method         string
	Route          string
	Capability     string
	Headers        map[string]string
	PathParameters map[string]string
	Body           []byte
}

type Principal struct {
	PrincipalID string
	TenantID    string
}

type Authorization int

const (
	AuthorizationDeny Authorization = iota
	AuthorizationAllow
	AuthorizationError
)

type DurableEffect struct {
	Kind    string
	Payload json.RawMessage
}

type HandlerResult struct {
	Data          json.RawMessage
	Status        int
	DurableEffect *DurableEffect
}

type FinalAuditRecord struct {
	State               RequestState
	AuthzReasonCode     *string
	ValidationErrorCode *string
	ExecutionErrorCode  *string
	HTTPStatus          int
}

type PrincipalResolver interface {
	Resolve(headers map[string]string) (*Principal, error)
}

type Authorizer interface {
	Authorize(principal Principal, route, capability string) Authorization
}

type RequestValidator interface {
	Validate(route string, pathParameters map[string]string, input json.RawMessage) (json.RawMessage, error)
}

type RequestHandler interface {
	Execute(route string, pathParameters map[string]string, principal Principal, input json.RawMessage) (HandlerResult, error)
}

type DurableStore interface {
	// CommitFinal atomically commits exactly one final audit record and any
	// supplied durable effect. Job/outbox/idempotency/audit must be one transaction.
	CommitFinal(record FinalAuditRecord, effect *DurableEffect) (committedAt string, err error)
}
