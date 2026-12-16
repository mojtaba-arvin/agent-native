package main

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"
)

func v01IntegrationToken(t *testing.T, key []byte, principal, tenant string) string {
	t.Helper()
	now := time.Now().Unix()
	grants := strings.Join([]string{
		"items.create~/items~-~0",
		"items.read~/items~-~0",
		"jobs.submit~/items/rebuild~-~0",
		"jobs.read~/jobs~-~0",
		"jobs.cancel~/jobs~-~0",
		"contracts.plan~/control/validate-plan~-~0",
	}, ",")
	payload := fmt.Sprintf(
		"AN-CAP-V1|agent-native|agent-native-api|%d|%d|%s|%s|%s",
		now-1, now+600, principal, tenant, grants,
	)
	mac := hmac.New(sha256.New, key)
	_, _ = mac.Write([]byte(payload))
	return "Bearer " + payload + "." + hex.EncodeToString(mac.Sum(nil))
}

func v01HTTPRequest(
	handler http.Handler,
	method, path, body, authorization, idempotencyKey string,
) *httptest.ResponseRecorder {
	request := httptest.NewRequest(method, path, strings.NewReader(body))
	request.Header.Set("Authorization", authorization)
	if method == http.MethodPost {
		request.Header.Set("Content-Type", "application/json")
	}
	if idempotencyKey != "" {
		request.Header.Set("Idempotency-Key", idempotencyKey)
	}
	recorder := httptest.NewRecorder()
	handler.ServeHTTP(recorder, request)
	return recorder
}

func TestV01PostgresHTTPContractIsTenantScopedAuditedAndIdempotent(t *testing.T) {
	encodedKey := os.Getenv("AGENT_NATIVE_TOKEN_HMAC_KEY_HEX")
	if os.Getenv("AGENT_NATIVE_E002_POSTGRES_DSN") == "" || encodedKey == "" {
		t.Skip("v0.1 PostgreSQL HTTP integration requires the explicit E-002 DSN and test identity key")
	}
	key, err := hex.DecodeString(encodedKey)
	if err != nil {
		t.Fatal(err)
	}
	service, err := newV01ServiceFromEnv()
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = service.store.Close() }()
	handler := &application{v01: service}
	tenantAToken := v01IntegrationToken(t, key, "principal-a", "tenant-a")
	tenantBToken := v01IntegrationToken(t, key, "principal-b", "tenant-b")

	before, err := service.store.Recover(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	itemName := "http-item-" + strings.ReplaceAll(mustV01RequestID(t), "-", "")
	itemKey := "item-" + strings.ReplaceAll(mustV01RequestID(t), "-", "")
	createItem := v01HTTPResponse(t, v01HTTPRequest(handler, http.MethodPost, "/items", fmt.Sprintf(`{"name":%q}`, itemName), tenantAToken, itemKey))
	if createItem.Code != http.StatusCreated {
		t.Fatalf("create item status=%d body=%s", createItem.Code, createItem.Body.String())
	}
	createItemData := v01Data(t, createItem.BodyData)
	itemID := createItemData["id"].(string)
	if createItemData["name"] != itemName {
		t.Fatalf("created item name mismatch: %#v", createItemData)
	}
	replayedItem := v01HTTPResponse(t, v01HTTPRequest(handler, http.MethodPost, "/items", fmt.Sprintf(`{"name":%q}`, itemName), tenantAToken, itemKey))
	if replayedItem.Code != http.StatusCreated || v01Data(t, replayedItem.BodyData)["id"] != itemID {
		t.Fatalf("item replay did not return original item: status=%d body=%#v", replayedItem.Code, replayedItem.BodyData)
	}

	readItem := v01HTTPResponse(t, v01HTTPRequest(handler, http.MethodGet, "/items/"+itemID, "", tenantAToken, ""))
	if readItem.Code != http.StatusOK || v01Data(t, readItem.BodyData)["name"] != itemName {
		t.Fatalf("tenant item read failed: status=%d body=%#v", readItem.Code, readItem.BodyData)
	}
	deniedItem := v01HTTPResponse(t, v01HTTPRequest(handler, http.MethodGet, "/items/"+itemID, "", tenantBToken, ""))
	if deniedItem.Code != http.StatusForbidden {
		t.Fatalf("cross-tenant item read status=%d body=%#v", deniedItem.Code, deniedItem.BodyData)
	}

	jobKey := "job-" + strings.ReplaceAll(mustV01RequestID(t), "-", "")
	createJob := v01HTTPResponse(t, v01HTTPRequest(handler, http.MethodPost, "/items/rebuild", "{}", tenantAToken, jobKey))
	if createJob.Code != http.StatusAccepted {
		t.Fatalf("job admission status=%d body=%s", createJob.Code, createJob.Body.String())
	}
	jobID := v01Data(t, createJob.BodyData)["id"].(string)
	replayedJob := v01HTTPResponse(t, v01HTTPRequest(handler, http.MethodPost, "/items/rebuild", "{}", tenantAToken, jobKey))
	if replayedJob.Code != http.StatusAccepted || v01Data(t, replayedJob.BodyData)["id"] != jobID {
		t.Fatalf("job replay did not return original job: status=%d body=%#v", replayedJob.Code, replayedJob.BodyData)
	}
	readJob := v01HTTPResponse(t, v01HTTPRequest(handler, http.MethodGet, "/jobs/"+jobID, "", tenantAToken, ""))
	if readJob.Code != http.StatusOK || v01Data(t, readJob.BodyData)["id"] != jobID {
		t.Fatalf("tenant job read failed: status=%d body=%#v", readJob.Code, readJob.BodyData)
	}
	cancelJob := v01HTTPResponse(t, v01HTTPRequest(handler, http.MethodPost, "/jobs/"+jobID+"/cancel", "{}", tenantAToken, ""))
	if cancelJob.Code != http.StatusOK || v01Data(t, cancelJob.BodyData)["id"] != jobID {
		t.Fatalf("durable cancellation request failed: status=%d body=%#v", cancelJob.Code, cancelJob.BodyData)
	}

	plan := v01HTTPResponse(t, v01HTTPRequest(handler, http.MethodPost, "/control/validate-plan", `{"operation_name":"items.create","base_revision":"main"}`, tenantAToken, ""))
	if plan.Code != http.StatusOK || v01Data(t, plan.BodyData)["valid"] != true {
		t.Fatalf("validate-plan contract failed: status=%d body=%#v", plan.Code, plan.BodyData)
	}
	after, err := service.store.Recover(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	if delta := after.Audit - before.Audit; delta != 9 {
		t.Fatalf("expected exactly one final audit per HTTP request, audit delta=%d before=%+v after=%+v", delta, before, after)
	}
}

type v01HTTPDecoded struct {
	*httptest.ResponseRecorder
	BodyData map[string]any
}

func v01HTTPResponse(t *testing.T, recorder *httptest.ResponseRecorder) v01HTTPDecoded {
	t.Helper()
	var body map[string]any
	if err := json.Unmarshal(recorder.Body.Bytes(), &body); err != nil {
		t.Fatalf("decode HTTP response: %v body=%q", err, recorder.Body.String())
	}
	if body["request_id"] == "" || recorder.Header().Get("X-Request-ID") == "" {
		t.Fatalf("response did not expose a request ID: headers=%v body=%#v", recorder.Header(), body)
	}
	return v01HTTPDecoded{ResponseRecorder: recorder, BodyData: body}
}

func v01Data(t *testing.T, body map[string]any) map[string]any {
	t.Helper()
	data, ok := body["data"].(map[string]any)
	if !ok {
		t.Fatalf("response data is not an object: %#v", body)
	}
	return data
}

func mustV01RequestID(t *testing.T) string {
	t.Helper()
	value, err := newV01RequestID()
	if err != nil {
		t.Fatal(err)
	}
	return value
}


func TestValidateV01InputAcceptsDeterministicUUIDResourceIDs(t *testing.T) {
	for _, template := range []string{"/items/{id}", "/jobs/{id}", "/jobs/{id}/cancel"} {
		route := v01Route{template: template}
		if got := validateV01Input(route, map[string]string{"id": "00000000-0000-0000-0000-000000000001"}, nil, ""); got != "" {
			t.Fatalf("validateV01Input(%s) rejected deterministic UUID fixture: %s", template, got)
		}
	}
	if validV01TraceID("00000000-0000-0000-0000-000000000001") {
		t.Fatal("resource-ID compatibility must not weaken trace-ID validation")
	}
}
