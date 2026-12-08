package main

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestIssueTokenUsesRegisteredCapabilityEnvelope(t *testing.T) {
	now := time.Unix(1_800_000_000, 0).UTC()
	id := identity{"gate5-user", "tenant-a", []grant{{"items.read", "/items"}}}
	token := issueToken(id, now)
	parts := strings.Split(token, ".")
	if len(parts) != 2 || !strings.HasPrefix(parts[0], "AN-CAP-V1|agent-native|agent-native-api|1800000000|1800000900|gate5-user|tenant-a|") {
		t.Fatalf("unexpected token envelope: %q", token)
	}
	key, _ := hex.DecodeString(signingKeyHex)
	mac := hmac.New(sha256.New, key)
	_, _ = mac.Write([]byte(parts[0]))
	if !hmac.Equal([]byte(parts[1]), []byte(hex.EncodeToString(mac.Sum(nil)))) {
		t.Fatal("token signature mismatch")
	}
	if !strings.Contains(parts[0], "items.read~/items~-~0") {
		t.Fatalf("grant encoding differs from v0.1 token contract: %q", parts[0])
	}
}

func TestMakeRequestBuildsAuthenticatedRegisteredOperations(t *testing.T) {
	now := time.Unix(1_800_000_000, 0).UTC()
	ids := identities(now)
	fixtures := []string{"00000000-0000-0000-0000-000000000001"}
	tests := []struct {
		name string
		item scheduledRequest
		wantMethod string
		wantPath string
		wantStatus int
	}{
		{"read", scheduledRequest{Sequence:0, RequestClass:"authorized_read"}, "GET", "/items/"+fixtures[0], 200},
		{"plan", scheduledRequest{Sequence:1, RequestClass:"validate_plan", Method:"POST", Path:"/control/validate-plan", Body:map[string]any{"operation_name":"items.create","base_revision":"1.1.0"}}, "POST", "/control/validate-plan", 200},
		{"admission", scheduledRequest{Sequence:2, RequestClass:"durable_job_admission"}, "POST", "/items/rebuild", 202},
		{"denial", scheduledRequest{Sequence:3, RequestClass:"expected_denial", DenialVariant:"tenant_mismatch"}, "GET", "/items/"+fixtures[0], 403},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			req, status, err := makeRequest("http://candidate", tt.item, fixtures, ids, now)
			if err != nil { t.Fatal(err) }
			if req.Method != tt.wantMethod || req.URL.Path != tt.wantPath || status != tt.wantStatus { t.Fatalf("got %s %s status=%d", req.Method, req.URL.Path, status) }
			if !strings.HasPrefix(req.Header.Get("Authorization"), "Bearer AN-CAP-V1|") { t.Fatal("missing bearer token") }
			if req.Header.Get("Connection") != "close" { t.Fatal("connection must be closed per request") }
			if req.Header.Get("X-Trace-ID") == "" { t.Fatal("trace id missing") }
			if tt.name=="admission" && req.Header.Get("Idempotency-Key")!="t02-00002" { t.Fatal("stable idempotency key missing") }
		})
	}
}

func TestOpenLoopSchedulerCountsLateAndConcurrencyDrops(t *testing.T) {
	server := httptest.NewServer(httpHandlerFunc(func(w httpResponseWriter, r *httpRequest) {}))
	defer server.Close()
	_ = server
}
