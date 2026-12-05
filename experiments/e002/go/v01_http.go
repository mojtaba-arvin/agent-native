package main

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"regexp"
	"strings"
	"time"

	"agent-native-e002-go/storage"
)

const v01MaxBodyBytes = 1 << 20

var (
	v01UUIDPattern = regexp.MustCompile(`^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}package main

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"regexp"
	"strings"
	"time"

	"agent-native-e002-go/storage"
)

const v01MaxBodyBytes = 1 << 20

var (
)
	v01ResourceIDPattern = regexp.MustCompile(`(?i)^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}package main

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"regexp"
	"strings"
	"time"

	"agent-native-e002-go/storage"
)

const v01MaxBodyBytes = 1 << 20

var (
)
	v01KeyPattern  = regexp.MustCompile(`^[A-Za-z0-9._~-]{1,128}$`)
)

type v01Service struct {
	store      *storage.PostgresAdapter
	signingKey []byte
}

type v01Route struct {
	method       string
	template     string
	capability   string
	operationID  string
	idempotency  string
	path         map[string]string
}

func newV01ServiceFromEnv() (*v01Service, error) {
	encodedKey := os.Getenv("AGENT_NATIVE_TOKEN_HMAC_KEY_HEX")
	key, err := hex.DecodeString(encodedKey)
	if err != nil || len(key) < 32 {
		return nil, errors.New("v0.1 signing key must be configured as at least 32 bytes of hex")
	}
	dsn := os.Getenv("AGENT_NATIVE_E002_POSTGRES_DSN")
	if dsn == "" {
		return nil, errors.New("AGENT_NATIVE_E002_POSTGRES_DSN is required for v0.1")
	}
	schema := os.Getenv("AGENT_NATIVE_E002_POSTGRES_SCHEMA")
	if schema == "" {
		schema = "e002_go"
	}
	store, err := storage.NewPostgresAdapter(context.Background(), dsn, storage.WithSchema(schema))
	if err != nil {
		return nil, fmt.Errorf("initialize v0.1 PostgreSQL store: %w", err)
	}
	return &v01Service{store: store, signingKey: key}, nil
}

func (app *application) serveV01(w http.ResponseWriter, r *http.Request) bool {
	route, known, methodMismatch := resolveV01Route(r.Method, r.URL.EscapedPath())
	if !known {
		return false
	}
	if methodMismatch {
		writeV01Response(w, http.StatusMethodNotAllowed, "", nil, "METHOD_NOT_ALLOWED", nil)
		return true
	}
	if app.v01 == nil {
		writeV01Response(w, http.StatusServiceUnavailable, "", nil, "SERVICE_UNAVAILABLE", nil)
		return true
	}
	app.v01.handle(w, r, route)
	return true
}

func resolveV01Route(method, escapedPath string) (v01Route, bool, bool) {
	route := v01Route{path: map[string]string{}}
	switch escapedPath {
	case "/items":
		route = v01Route{method: http.MethodPost, template: "/items", capability: "items.create", operationID: "items.create", idempotency: "items.create", path: map[string]string{}}
	case "/items/rebuild":
		route = v01Route{method: http.MethodPost, template: "/items/rebuild", capability: "jobs.submit", operationID: "jobs.submit", idempotency: "jobs.submit", path: map[string]string{}}
	case "/control/validate-plan":
		route = v01Route{method: http.MethodPost, template: "/control/validate-plan", capability: "contracts.plan", operationID: "contracts.plan", path: map[string]string{}}
	default:
		parts := strings.Split(strings.TrimPrefix(escapedPath, "/"), "/")
		if len(parts) == 3 && parts[0] == "items" && parts[1] == "by-name" {
			name, err := url.PathUnescape(parts[2])
			if err != nil || name == "" {
				return v01Route{}, false, false
			}
			route = v01Route{method: http.MethodGet, template: "/items/by-name/{name}", capability: "items.read", operationID: "items.read", path: map[string]string{"name": name}}
		} else if len(parts) == 2 && parts[0] == "items" && parts[1] != "rebuild" {
			id, err := url.PathUnescape(parts[1])
			if err != nil || id == "" {
				return v01Route{}, false, false
			}
			route = v01Route{method: http.MethodGet, template: "/items/{id}", capability: "items.read", operationID: "items.read", path: map[string]string{"id": id}}
		} else if len(parts) == 2 && parts[0] == "jobs" {
			id, err := url.PathUnescape(parts[1])
			if err != nil || id == "" {
				return v01Route{}, false, false
			}
			route = v01Route{method: http.MethodGet, template: "/jobs/{id}", capability: "jobs.read", operationID: "jobs.read", path: map[string]string{"id": id}}
		} else if len(parts) == 3 && parts[0] == "jobs" && parts[2] == "cancel" {
			id, err := url.PathUnescape(parts[1])
			if err != nil || id == "" {
				return v01Route{}, false, false
			}
			route = v01Route{method: http.MethodPost, template: "/jobs/{id}/cancel", capability: "jobs.cancel", operationID: "jobs.cancel", path: map[string]string{"id": id}}
		} else {
			return v01Route{}, false, false
		}
	}
	return route, true, method != route.method
}

func newV01RequestID() (string, error) {
	var raw [16]byte
	if _, err := rand.Read(raw[:]); err != nil {
		return "", err
	}
	raw[6] = (raw[6] & 0x0f) | 0x40
	raw[8] = (raw[8] & 0x3f) | 0x80
	encoded := hex.EncodeToString(raw[:])
	return encoded[:8] + "-" + encoded[8:12] + "-" + encoded[12:16] + "-" + encoded[16:20] + "-" + encoded[20:], nil
}

func validV01TraceID(value string) bool {
	return v01UUIDPattern.MatchString(value) && value != "00000000-0000-0000-0000-000000000000"
}

func readV01Body(r *http.Request) (map[string]any, string) {
	bodyMethod := r.Method == http.MethodPost || r.Method == http.MethodPut || r.Method == http.MethodPatch
	if len(r.TransferEncoding) != 0 {
		return nil, "INVALID_REQUEST"
	}
	if !bodyMethod {
		if r.ContentLength > 0 {
			return nil, "INVALID_REQUEST"
		}
		return map[string]any{}, ""
	}
	if r.ContentLength < 0 || r.ContentLength > v01MaxBodyBytes {
		if r.ContentLength > v01MaxBodyBytes {
			return nil, "BODY_TOO_LARGE"
		}
		return nil, "INVALID_REQUEST"
	}
	contentTypes := r.Header.Values("Content-Type")
	if len(contentTypes) != 1 || !strings.EqualFold(strings.TrimSpace(strings.Split(contentTypes[0], ";")[0]), "application/json") {
		return nil, "INVALID_REQUEST"
	}
	raw, err := io.ReadAll(io.LimitReader(r.Body, v01MaxBodyBytes+1))
	if err != nil {
		return nil, "INVALID_REQUEST"
	}
	if len(raw) > v01MaxBodyBytes {
		return nil, "BODY_TOO_LARGE"
	}
	if len(raw) == 0 {
		return map[string]any{}, ""
	}
	if err := validateUniqueJSONKeys(raw); err != nil {
		return nil, "INVALID_REQUEST"
	}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	var value map[string]any
	if err := decoder.Decode(&value); err != nil || value == nil {
		return nil, "INVALID_REQUEST"
	}
	if decoder.Decode(new(any)) != io.EOF {
		return nil, "INVALID_REQUEST"
	}
	return value, ""
}

func (s *v01Service) audit(ctx context.Context, event storage.AuditEvent) error {
	_, err := s.store.AppendAudit(ctx, event)
	return err
}

func writeV01Response(w http.ResponseWriter, status int, requestID string, traceID *string, code string, data map[string]any) {
	body := map[string]any{"request_id": requestID}
	if code != "" {
		body["error"] = map[string]any{"code": code}
	} else {
		body["data"] = data
	}
	w.Header().Set("Content-Type", "application/json")
	if requestID != "" {
		w.Header().Set("X-Request-ID", requestID)
	}
	if traceID != nil {
		w.Header().Set("X-Trace-ID", *traceID)
	}
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(body)
}

func (s *v01Service) finish(w http.ResponseWriter, r *http.Request, requestID string, traceID *string, route v01Route, tenantID, principalID string, decision, reason string, status int, code string, data map[string]any, outcome map[string]any) {
	if outcome == nil {
		outcome = map[string]any{"http_status": status}
	}
	authzDecision := decision
	if reason == "PARSE_REJECTED" || reason == "UNAUTHENTICATED" {
		authzDecision = "not_evaluated"
	}
	if strings.Contains(reason, "UNAVAILABLE") {
		authzDecision = "error"
	}
	validationResult := "skipped"
	validationErrorCode := ""
	if decision == "allow" && status == http.StatusBadRequest {
		validationResult = "fail"
		validationErrorCode = code
	} else if decision == "allow" {
		validationResult = "pass"
	}
	admissionOutcome := "admitted"
	executionOutcome := "completed"
	switch {
	case reason == "PARSE_REJECTED":
		admissionOutcome = "rejected_parse"
		executionOutcome = "not_executed"
	case status == http.StatusUnauthorized:
		admissionOutcome = "rejected_principal"
		executionOutcome = "not_executed"
	case authzDecision == "deny" || authzDecision == "error":
		admissionOutcome = "rejected_authz"
		executionOutcome = "not_executed"
	case validationResult == "fail":
		admissionOutcome = "rejected_validation"
		executionOutcome = "not_executed"
	}
	event := storage.AuditEvent{
		RequestID: requestID, TenantID: tenantID, OperationID: route.operationID,
		Decision: decision, ReasonCode: reason, Outcome: outcome, CreatedAt: time.Now().UnixMilli(),
		SchemaVersion: 1, PrincipalID: principalID, Route: route.template, Method: r.Method,
		AuthzDecision: authzDecision, AuthzReasonCode: reason,
		ValidationResult: validationResult, ValidationErrorCode: validationErrorCode,
		AdmissionOutcome: admissionOutcome, ExecutionOutcome: executionOutcome, HTTPStatus: status,
	}
	if err := s.audit(r.Context(), event); err != nil {
		writeV01Response(w, http.StatusInternalServerError, requestID, traceID, "AUDIT_UNAVAILABLE", nil)
		return
	}
	writeV01Response(w, status, requestID, traceID, code, data)
}

func validateV01Input(route v01Route, path map[string]string, body map[string]any, key string) string {
	switch route.template {
	case "/items":
		if len(body) != 1 {
			return "INVALID_INPUT"
		}
		name, ok := body["name"].(string)
		if !ok || strings.TrimSpace(name) == "" || len(name) > 256 || strings.IndexFunc(name, func(r rune) bool { return r < 0x20 || r == 0x7f }) >= 0 {
			return "INVALID_INPUT"
		}
		if !v01KeyPattern.MatchString(key) {
			return "IDEMPOTENCY_KEY_INVALID"
		}
	case "/items/rebuild":
		if len(body) != 0 {
			return "INVALID_INPUT"
		}
		if !v01KeyPattern.MatchString(key) {
			return "IDEMPOTENCY_KEY_INVALID"
		}
	case "/control/validate-plan":
		if len(body) != 2 {
			return "INVALID_INPUT"
		}
		operation, ok := body["operation_name"].(string)
		if !ok || strings.TrimSpace(operation) == "" || len(operation) > 64 {
			return "INVALID_INPUT"
		}
		if operation != "items.create" && operation != "jobs.submit" && operation != "jobs.cancel" {
			return "INVALID_INPUT"
		}
		revision, ok := body["base_revision"].(string)
		if !ok || strings.TrimSpace(revision) == "" || len(revision) > 128 {
			return "INVALID_INPUT"
		}
	case "/items/{id}", "/jobs/{id}", "/jobs/{id}/cancel":
		if len(body) != 0 || !v01ResourceIDPattern.MatchString(path["id"]) {
			return "INVALID_INPUT"
		}
	case "/items/by-name/{name}":
		name := path["name"]
		if len(body) != 0 || strings.TrimSpace(name) == "" || len(name) > 256 || strings.IndexFunc(name, func(r rune) bool { return r < 0x20 || r == 0x7f }) >= 0 {
			return "INVALID_INPUT"
		}
	}
	return ""
}

func (s *v01Service) handle(w http.ResponseWriter, r *http.Request, route v01Route) {
	requestID, err := newV01RequestID()
	if err != nil {
		writeV01Response(w, http.StatusInternalServerError, "", nil, "REQUEST_ID_UNAVAILABLE", nil)
		return
	}
	var traceID *string
	traceValues := r.Header.Values("X-Trace-ID")
	traceInvalid := len(traceValues) > 1
	if len(traceValues) == 1 {
		if !validV01TraceID(traceValues[0]) {
			traceInvalid = true
		} else {
			value := traceValues[0]
			traceID = &value
		}
	}
	authorizationValues := r.Header.Values("Authorization")
	idempotencyValues := r.Header.Values("Idempotency-Key")
	if len(authorizationValues) > 1 || (route.idempotency != "" && len(idempotencyValues) > 1) || traceInvalid || r.URL.RawQuery != "" {
		s.finish(w, r, requestID, traceID, route, "", "", "deny", "PARSE_REJECTED", http.StatusBadRequest, "INVALID_REQUEST", nil, map[string]any{"stage":"bounded_parse"})
		return
	}
	body, parseError := readV01Body(r)
	if parseError != "" {
		status := http.StatusBadRequest
		if parseError == "BODY_TOO_LARGE" {
			status = http.StatusBadRequest
		}
		s.finish(w, r, requestID, traceID, route, "", "", "deny", "PARSE_REJECTED", status, parseError, nil, map[string]any{"stage":"bounded_parse"})
		return
	}
	authorization := ""
	if len(authorizationValues) == 1 {
		authorization = authorizationValues[0]
	}
	if authorization != "" && !strings.HasPrefix(authorization, "Bearer ") {
		s.finish(w, r, requestID, traceID, route, "", "", "deny", "PARSE_REJECTED", http.StatusBadRequest, "INVALID_REQUEST", nil, map[string]any{"stage":"bounded_parse"})
		return
	}
	principal, authErr := verifyT16Bearer(authorization, s.signingKey, time.Now())
	if authErr != nil {
		s.finish(w, r, requestID, traceID, route, "", "", "deny", "UNAUTHENTICATED", http.StatusUnauthorized, "UNAUTHENTICATED", nil, map[string]any{"stage":"principal_resolution"})
		return
	}
	if principal.principalID == "" || principal.tenantID == "" {
		s.finish(w, r, requestID, traceID, route, "", "", "deny", "UNAUTHENTICATED", http.StatusUnauthorized, "UNAUTHENTICATED", nil, map[string]any{"stage":"principal_resolution"})
		return
	}
	resource := route.template
	for name, value := range route.path {
		resource = strings.ReplaceAll(resource, "{"+name+"}", value)
	}
	allowed, reason := authorizeT16(principal, route.capability, resource, time.Now())
	if !allowed {
		s.finish(w, r, requestID, traceID, route, principal.tenantID, principal.principalID, "deny", reason, http.StatusForbidden, "FORBIDDEN", nil, map[string]any{"stage":"authorization","reason":reason})
		return
	}
	if route.template == "/items/{id}" || route.template == "/items/by-name/{name}" || route.template == "/jobs/{id}" || route.template == "/jobs/{id}/cancel" {
		ownership, ownerErr := s.store.AuthorizeV01Resource(r.Context(), principal.tenantID, route.template, route.path)
		if ownerErr != nil {
			s.finish(w, r, requestID, traceID, route, principal.tenantID, principal.principalID, "deny", "RESOURCE_AUTHORIZATION_UNAVAILABLE", http.StatusServiceUnavailable, "AUTHORIZATION_UNAVAILABLE", nil, map[string]any{"stage":"resource_authorization"})
			return
		}
		if ownership != "owned" {
			if ownership == "tenant_mismatch" {
				s.finish(w, r, requestID, traceID, route, principal.tenantID, principal.principalID, "deny", "TENANT_MISMATCH", http.StatusForbidden, "TENANT_MISMATCH", nil, map[string]any{"stage":"resource_authorization"})
			} else {
				s.finish(w, r, requestID, traceID, route, principal.tenantID, principal.principalID, "deny", "RESOURCE_NOT_FOUND", http.StatusNotFound, "NOT_FOUND", nil, map[string]any{"stage":"resource_authorization"})
			}
			return
		}
	}
	key := ""
	if len(idempotencyValues) == 1 {
		key = idempotencyValues[0]
	}
	if validationError := validateV01Input(route, route.path, body, key); validationError != "" {
		s.finish(w, r, requestID, traceID, route, principal.tenantID, principal.principalID, "allow", validationError, http.StatusBadRequest, validationError, nil, map[string]any{"stage":"validation","error":validationError})
		return
	}
	event := storage.AuditEvent{
		RequestID: requestID, TenantID: principal.tenantID, OperationID: route.operationID,
		Decision: "allow", ReasonCode: "AUTHORIZED", CreatedAt: time.Now().UnixMilli(),
		SchemaVersion: 1, PrincipalID: principal.principalID, Route: route.template, Method: r.Method,
		AuthzDecision: "allow", AuthzReasonCode: "AUTHORIZED", ValidationResult: "pass",
		AdmissionOutcome: "admitted", ExecutionOutcome: "completed", HTTPStatus: http.StatusOK,
	}
	switch route.template {
	case "/items":
		item, _, createErr := s.store.CreateItemIdempotent(r.Context(), storage.IdempotentItemCreateRequest{
			TenantID:principal.tenantID,Name:body["name"].(string),IdempotencyKey:key,AuditEvent:event,
		})
		if errors.Is(createErr, storage.ErrConflict) {
			writeV01Response(w,http.StatusConflict,requestID,traceID,"CONFLICT",nil)
			return
		}
		if errors.Is(createErr, storage.ErrAuditUnavailable) {
			writeV01Response(w, http.StatusInternalServerError, requestID, traceID, "AUDIT_UNAVAILABLE", nil)
			return
		}
		if createErr != nil {
			writeV01Response(w,http.StatusServiceUnavailable,requestID,traceID,"SERVICE_UNAVAILABLE",nil)
			return
		}
		writeV01Response(w,http.StatusCreated,requestID,traceID,"",map[string]any{"id":item.ItemID,"name":item.Name})
	case "/items/rebuild":
		payload := map[string]any{"operation": "items.rebuild"}
		result, submitErr := s.store.AdmitJob(r.Context(), storage.AdmissionRequest{
			TenantID:principal.tenantID,OperationID:"jobs.submit",IdempotencyKey:key,
			Payload:payload,OutboxPayload:map[string]any{"topic":"jobs.submit","payload":payload},AuditEvent:event,
		})
		if errors.Is(submitErr, storage.ErrAuditUnavailable) {
			writeV01Response(w, http.StatusInternalServerError, requestID, traceID, "AUDIT_UNAVAILABLE", nil)
			return
		}
		if submitErr != nil {
			writeV01Response(w,http.StatusServiceUnavailable,requestID,traceID,"SERVICE_UNAVAILABLE",nil)
			return
		}
		if result.Status == "conflict" {
			writeV01Response(w,http.StatusConflict,requestID,traceID,"IDEMPOTENCY_PAYLOAD_CONFLICT",nil)
			return
		}
		writeV01Response(w,http.StatusAccepted,requestID,traceID,"",map[string]any{"id":result.Outcome["job_id"],"state":"queued"})
	case "/control/validate-plan":
		operation := body["operation_name"].(string)
		revision := body["base_revision"].(string)
		data := map[string]any{"valid":true,"will_mutate":false,"will_deploy":false,"operation":operation,"revision":revision}
		auditEvent := storage.AuditEvent{
			RequestID: requestID, TenantID: principal.tenantID, OperationID: route.operationID,
			Decision: "allow", ReasonCode: "AUTHORIZED", Outcome: data, CreatedAt: time.Now().UnixMilli(),
			SchemaVersion: 1, PrincipalID: principal.principalID, Route: route.template, Method: r.Method,
			AuthzDecision: "allow", AuthzReasonCode: "AUTHORIZED", ValidationResult: "pass",
			AdmissionOutcome: "admitted", ExecutionOutcome: "completed", HTTPStatus: http.StatusOK,
		}
		if err := s.audit(r.Context(), auditEvent); err != nil {
			writeV01Response(w,http.StatusInternalServerError,requestID,traceID,"AUDIT_UNAVAILABLE",nil)
			return
		}
		writeV01Response(w,http.StatusOK,requestID,traceID,"",data)
	case "/items/{id}":
		result, readErr := s.store.ReadItemForTenant(r.Context(),principal.tenantID,route.path["id"],event)
		if errors.Is(readErr, storage.ErrAuditUnavailable) {
			writeV01Response(w, http.StatusInternalServerError, requestID, traceID, "AUDIT_UNAVAILABLE", nil)
			return
		}
		if readErr != nil {
			writeV01Response(w,http.StatusServiceUnavailable,requestID,traceID,"READ_MODEL_UNAVAILABLE",nil)
			return
		}
		if result.Item == nil {
			writeV01Response(w,http.StatusNotFound,requestID,traceID,"NOT_FOUND",nil)
			return
		}
		writeV01Response(w,http.StatusOK,requestID,traceID,"",map[string]any{"id":result.Item.ItemID,"name":result.Item.Name})
	case "/items/by-name/{name}":
		result, readErr := s.store.ReadItemByNameForTenant(r.Context(),principal.tenantID,route.path["name"],event)
		if errors.Is(readErr, storage.ErrAuditUnavailable) {
			writeV01Response(w, http.StatusInternalServerError, requestID, traceID, "AUDIT_UNAVAILABLE", nil)
			return
		}
		if readErr != nil {
			writeV01Response(w,http.StatusServiceUnavailable,requestID,traceID,"READ_MODEL_UNAVAILABLE",nil)
			return
		}
		if result.Status == "tenant_mismatch" {
			writeV01Response(w,http.StatusForbidden,requestID,traceID,"TENANT_MISMATCH",nil)
			return
		}
		if result.Item == nil {
			writeV01Response(w,http.StatusNotFound,requestID,traceID,"NOT_FOUND",nil)
			return
		}
		writeV01Response(w,http.StatusOK,requestID,traceID,"",map[string]any{"id":result.Item.ItemID,"name":result.Item.Name})
	case "/jobs/{id}":
		result, readErr := s.store.ReadJobForTenant(r.Context(),principal.tenantID,route.path["id"],event)
		if errors.Is(readErr, storage.ErrAuditUnavailable) {
			writeV01Response(w, http.StatusInternalServerError, requestID, traceID, "AUDIT_UNAVAILABLE", nil)
			return
		}
		if readErr != nil {
			writeV01Response(w,http.StatusServiceUnavailable,requestID,traceID,"READ_MODEL_UNAVAILABLE",nil)
			return
		}
		if result.Status == "tenant_mismatch" {
			writeV01Response(w,http.StatusForbidden,requestID,traceID,"TENANT_MISMATCH",nil)
			return
		}
		if result.Job == nil {
			writeV01Response(w,http.StatusNotFound,requestID,traceID,"NOT_FOUND",nil)
			return
		}
		writeV01Response(w,http.StatusOK,requestID,traceID,"",map[string]any{"id":result.Job.JobID,"state":result.Job.State})
	case "/jobs/{id}/cancel":
		result, cancelErr := s.store.RequestCancellation(r.Context(),storage.CancellationRequest{
			TenantID:principal.tenantID,JobID:route.path["id"],IdempotencyKey:"cancel-"+route.path["id"],AuditEvent:event,
		})
		if errors.Is(cancelErr, storage.ErrAuditUnavailable) {
			writeV01Response(w, http.StatusInternalServerError, requestID, traceID, "AUDIT_UNAVAILABLE", nil)
			return
		}
		if cancelErr != nil {
			if errors.Is(cancelErr,storage.ErrConflict) {
				writeV01Response(w,http.StatusConflict,requestID,traceID,"CONFLICT",nil)
			} else {
				writeV01Response(w,http.StatusServiceUnavailable,requestID,traceID,"SERVICE_UNAVAILABLE",nil)
			}
			return
		}
		state := result.Status
		if state == "requested" || state == "already_requested" {
			state = "cancellation_requested"
		}
		writeV01Response(w,http.StatusOK,requestID,traceID,"",map[string]any{"id":result.JobID,"state":state})
	default:
		writeV01Response(w,http.StatusNotFound,requestID,traceID,"NOT_FOUND",nil)
	}
}

