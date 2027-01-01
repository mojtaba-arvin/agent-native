package main

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"strings"
	"testing"
	"net/http"
	"net/http/httptest"
	"time"
)

func TestIssueTokenUsesRegisteredCapabilityEnvelope(t *testing.T) {
	now := time.Unix(1_800_000_000, 0).UTC()
	id := identity{"gate5-user", "tenant-a", []grant{{"items.read", "/items"}}}
	token := issueToken(id, now)
	separator := strings.LastIndex(token, ".")
	if separator <= 0 || separator == len(token)-1 {
		t.Fatalf("token signature separator is missing: %q", token)
	}
	payload, signature := token[:separator], token[separator+1:]
	if !strings.HasPrefix(payload, "AN-CAP-V1|agent-native|agent-native-api|1800000000|1800000900|gate5-user|tenant-a|") {
		t.Fatalf("unexpected token envelope: %q", token)
	}
	key, _ := hex.DecodeString(signingKeyHex)
	mac := hmac.New(sha256.New, key)
	_, _ = mac.Write([]byte(payload))
	if !hmac.Equal([]byte(signature), []byte(hex.EncodeToString(mac.Sum(nil)))) {
		t.Fatal("token signature mismatch")
	}
	if !strings.Contains(payload, "items.read~/items~-~0") {
		t.Fatalf("grant encoding differs from v0.1 token contract: %q", payload)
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
			req, status, err := makeRequest("http://candidate", tt.item, fixtures, ids, now, "test-seed")
			if err != nil { t.Fatal(err) }
			if req.Method != tt.wantMethod || req.URL.Path != tt.wantPath || status != tt.wantStatus { t.Fatalf("got %s %s status=%d", req.Method, req.URL.Path, status) }
			if !strings.HasPrefix(req.Header.Get("Authorization"), "Bearer AN-CAP-V1|") { t.Fatal("missing bearer token") }
			if req.Header.Get("Connection") != "close" { t.Fatal("connection must be closed per request") }
			if req.Header.Get("X-Trace-ID") == "" { t.Fatal("trace id missing") }
			if tt.name=="admission" && (!strings.HasPrefix(req.Header.Get("Idempotency-Key"),"t02-") || !strings.HasSuffix(req.Header.Get("Idempotency-Key"),"-00002")) { t.Fatal("stable idempotency key missing") }
		})
	}
}


func TestDropReasonDistinguishesLateAndConcurrencyDrops(t *testing.T) {
	if got := dropReason(300*time.Millisecond, 250*time.Millisecond, true); got != "dropped_late" {
		t.Fatalf("late drop classification = %q", got)
	}
	if got := dropReason(5*time.Millisecond, 250*time.Millisecond, false); got != "dropped_concurrency" {
		t.Fatalf("concurrency drop classification = %q", got)
	}
	if got := dropReason(5*time.Millisecond, 250*time.Millisecond, true); got != "" {
		t.Fatalf("admitted arrival classified as drop = %q", got)
	}
}

func TestDropCountersSeparateLateAndConcurrencyReasons(t *testing.T) {
	var counts counters
	recordDrop(&counts, "dropped_late")
	recordDrop(&counts, "dropped_concurrency")
	recordDrop(&counts, "dropped_concurrency")
	if counts.Dropped != 3 || counts.DroppedLate != 1 || counts.DroppedConcurrency != 2 {
		t.Fatalf("drop reason counters mismatch: %+v", counts)
	}
	if counts.DroppedLate+counts.DroppedConcurrency != counts.Dropped {
		t.Fatal("drop reason counters must account for every dropped arrival")
	}
}

func TestRunOneRecordsTimeoutAndArrivalLateness(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		time.Sleep(100 * time.Millisecond)
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"data":{"item_id":"00000000-0000-0000-0000-000000000001"}}`))
	}))
	defer server.Close()
	client := &http.Client{Timeout: 10 * time.Millisecond}
	now := time.Now()
	planned := now.Add(-30 * time.Millisecond)
	out := make(chan result, 1)
	var counts counters
	ids := identities(now)
	item := scheduledRequest{Sequence: 0, RequestClass: "authorized_read"}
	runOne(client, server.URL, item, []string{"00000000-0000-0000-0000-000000000001"}, planned, ids, out, &counts, now, "timeout-test", 10*time.Millisecond)
	row := <-out
	if row.Outcome != "timeout" {
		t.Fatalf("timeout outcome = %q, error=%q", row.Outcome, row.Error)
	}
	if counts.TimedOut != 1 {
		t.Fatalf("timeout counter = %d, want 1", counts.TimedOut)
	}
	if counts.Late != 1 || row.ArrivalLatenessMS < 10 {
		t.Fatalf("late accounting mismatch: count=%d lateness_ms=%f", counts.Late, row.ArrivalLatenessMS)
	}
}

func TestRunOneRecordsConnectionClosePolicy(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		w.Header().Set("X-Request-ID", "00000000-0000-4000-8000-000000000001")
		w.Header().Set("X-Trace-ID", r.Header.Get("X-Trace-ID"))
		_, _ = w.Write([]byte(`{"data":{"item_id":"00000000-0000-0000-0000-000000000001"},"request_id":"00000000-0000-4000-8000-000000000001"}`))
	}))
	defer server.Close()
	transport := &http.Transport{DisableKeepAlives: true}
	defer transport.CloseIdleConnections()
	client := &http.Client{Transport: transport, Timeout: time.Second}
	now := time.Now()
	out := make(chan result, 1)
	var counts counters
	runOne(client, server.URL, scheduledRequest{Sequence: 0, RequestClass: "authorized_read"}, []string{"00000000-0000-0000-0000-000000000001"}, now, identities(now), out, &counts, now, "close-policy-test", 10*time.Millisecond)
	row := <-out
	if row.Outcome != "completed" {
		t.Fatalf("request outcome = %q, error=%q", row.Outcome, row.Error)
	}
	if !row.RequestCloseRequested || !row.ConnectionReuseDisabled {
		t.Fatalf("connection close policy not recorded: request_close=%t reuse_disabled=%t", row.RequestCloseRequested, row.ConnectionReuseDisabled)
	}
}


func TestTraceCountsExposeHTTPAndErrorCodes(t *testing.T) {
	rows := []result{
		{HTTPStatus: 200},
		{HTTPStatus: 403, ResponseErrorCode: "missing_capability", Error: "unexpected_status:403:expected:200"},
		{HTTPStatus: 429, ResponseErrorCode: "rate_limited", Error: "unexpected_status:429:expected:200"},
		{Outcome: "dropped_late", Error: "scheduler_late"},
	}

	statuses, codes, errors := traceCounts(rows)
	if statuses["200"] != 1 || statuses["403"] != 1 || statuses["429"] != 1 {
		t.Fatalf("unexpected HTTP status counts: %#v", statuses)
	}
	if codes["missing_capability"] != 1 || codes["rate_limited"] != 1 {
		t.Fatalf("unexpected response error-code counts: %#v", codes)
	}
	if errors["unexpected_status:403:expected:200"] != 1 || errors["unexpected_status:429:expected:200"] != 1 || errors["scheduler_late"] != 1 {
		t.Fatalf("unexpected error counts: %#v", errors)
	}
}
