// Package main implements the T02 rate-controlled, open-loop HTTP generator.
// Arrival times are anchored to the experiment start, never to prior completions.
package main

import (
	"bufio"
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"sync/atomic"
	"time"
)

const signingKeyHex = "000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f"

type scheduleFile struct {
	SpecID string `json:"spec_id"`
	Seed string `json:"seed"`
	RequestCount int `json:"request_count"`
	Schedule []scheduledRequest `json:"schedule"`
}
type fixtureFile struct { IDs []string `json:"item_ids"` }
type scheduledRequest struct {
	Sequence int `json:"sequence"`
	RequestClass string `json:"request_class"`
	DenialVariant string `json:"denial_variant,omitempty"`
	Method string `json:"method,omitempty"`
	Path string `json:"path,omitempty"`
	Body map[string]any `json:"body,omitempty"`
}
type grant struct { capability, resource string }
type identity struct { principal, tenant string; grants []grant }
type result struct {
	Sequence int `json:"sequence"`
	RequestClass string `json:"request_class"`
	DenialVariant string `json:"denial_variant,omitempty"`
	TraceID string `json:"trace_id,omitempty"`
	ConnectionHeader string `json:"connection_header,omitempty"`
	RequestCloseRequested bool `json:"request_close_requested"`
	ConnectionReuseDisabled bool `json:"connection_reuse_disabled"`
	PlannedAt string `json:"planned_at"`
	StartedAt string `json:"started_at,omitempty"`
	FinishedAt string `json:"finished_at,omitempty"`
	ArrivalLatenessMS float64 `json:"arrival_lateness_ms"`
	LatencyMS float64 `json:"latency_ms,omitempty"`
	Outcome string `json:"outcome"`
	HTTPStatus int `json:"http_status,omitempty"`
	ExpectedStatus int `json:"expected_status"`
	RequestID string `json:"request_id,omitempty"`
	ResponseSHA256 string `json:"response_sha256,omitempty"`
	ResponseRequestID string `json:"response_request_id,omitempty"`
	TraceIDEchoed bool `json:"trace_id_echoed"`
	ResponseErrorCode string `json:"response_error_code,omitempty"`
	PlanValid *bool `json:"plan_valid,omitempty"`
	JobID string `json:"job_id,omitempty"`
	ResourceID string `json:"resource_id,omitempty"`
	Error string `json:"error,omitempty"`
}
type counters struct {
	Offered int64 `json:"offered"`
	Admitted int64 `json:"admitted"`
	Completed int64 `json:"completed"`
	ExpectedDenied int64 `json:"expected_denied"`
	Rejected int64 `json:"rejected"`
	Late int64 `json:"late"`
	Dropped int64 `json:"dropped"`
	DroppedLate int64 `json:"dropped_late"`
	DroppedConcurrency int64 `json:"dropped_concurrency"`
	TimedOut int64 `json:"timed_out"`
}
type summary struct {
	SchemaVersion int `json:"schema_version"`
	Mode string `json:"mode"`
	TargetRPS int `json:"target_rps"`
	Concurrency int `json:"concurrency"`
	Seed string `json:"seed"`
	StartedAt string `json:"started_at"`
	FinishedAt string `json:"finished_at"`
	DurationSeconds float64 `json:"duration_seconds"`
	LateThresholdMS float64 `json:"late_threshold_ms"`
	MaxLatenessMS float64 `json:"max_lateness_ms"`
	Counters counters `json:"counters"`
	HTTPStatusCounts map[string]int `json:"http_status_counts"`
	ResponseErrorCodeCounts map[string]int `json:"response_error_code_counts"`
	ErrorCounts map[string]int `json:"error_counts"`
	TraceFile string `json:"trace_file"`
	TraceSHA256 string `json:"trace_sha256"`
}


func issueToken(id identity, now time.Time) string {
	grants := make([]string, 0, len(id.grants))
	for _, g := range id.grants { grants = append(grants, g.capability+"~"+g.resource+"~-~0") }
	payload := strings.Join([]string{"AN-CAP-V1","agent-native","agent-native-api",fmt.Sprint(now.Unix()),fmt.Sprint(now.Add(15*time.Minute).Unix()),id.principal,id.tenant,strings.Join(grants,",")}, "|")
	key, _ := hex.DecodeString(signingKeyHex)
	mac := hmac.New(sha256.New, key); _, _ = mac.Write([]byte(payload))
	return payload+"."+hex.EncodeToString(mac.Sum(nil))
}
func identities(now time.Time) map[string]identity {
	return map[string]identity{
		"user": {"gate5-user","tenant-a",[]grant{{"items.read","/items"},{"items.create","/items"},{"contracts.plan","/control/validate-plan"},{"jobs.submit","/items/rebuild"},{"jobs.read","/jobs"},{"jobs.cancel","/jobs"}}},
		"limited": {"gate5-limited","tenant-a",[]grant{{"contracts.plan","/control/validate-plan"}}},
		"tenant_b": {"gate5-tenant-b","tenant-b",[]grant{{"items.read","/items"}}},
	}
}
func expected(item scheduledRequest) (string, string, int, error) {
	switch item.RequestClass {
	case "authorized_read":
		return "user", "GET", 200, nil
	case "validate_plan":
		return "user", "POST", 200, nil
	case "durable_job_admission":
		return "user", "POST", 202, nil
	case "expected_denial":
		if item.DenialVariant == "missing_capability" { return "limited", "GET", 403, nil }
		if item.DenialVariant == "tenant_mismatch" { return "tenant_b", "GET", 403, nil }
		return "", "", 0, errors.New("unknown_denial_variant")
	default: return "", "", 0, fmt.Errorf("unknown_request_class:%s", item.RequestClass)
	}
}
func makeRequest(base string, item scheduledRequest, fixtures []string, ids map[string]identity, issued time.Time, seed string) (*http.Request, int, error) {
	key, method, status, err := expected(item); if err != nil { return nil, 0, err }
	path := item.Path
	if item.RequestClass == "authorized_read" || item.RequestClass == "expected_denial" {
		if path == "" { if len(fixtures)==0 { return nil, 0, errors.New("fixture_ids_required") }; path = "/items/"+fixtures[item.Sequence%len(fixtures)] }
	}
	if item.RequestClass == "durable_job_admission" { path = "/items/rebuild"; if item.Body == nil { item.Body = map[string]any{} } }
	if item.RequestClass == "validate_plan" && path == "" { path = "/control/validate-plan" }
	var body io.Reader
	if item.Body != nil { b, e := json.Marshal(item.Body); if e != nil { return nil,0,e }; body=bytes.NewReader(b) }
	req, err := http.NewRequest(method, strings.TrimRight(base,"/")+path, body); if err != nil { return nil,0,err }
	req.Header.Set("Authorization","Bearer "+issueToken(ids[key],issued))
	req.Header.Set("Accept","application/json"); req.Header.Set("X-Trace-ID", deterministicTrace(seed,item.Sequence))
	req.Header.Set("Connection","close"); req.Close=true
	if item.Body != nil { req.Header.Set("Content-Type","application/json") }
	if item.RequestClass == "durable_job_admission" { seedHash:=sha256.Sum256([]byte(seed)); req.Header.Set("Idempotency-Key",fmt.Sprintf("t02-%x-%05d",seedHash[:4],item.Sequence)) }
	return req,status,nil
}
func deterministicTrace(seed string, n int) string {
	h:=sha256.Sum256([]byte(fmt.Sprintf("agent-native-t02:%s:%d",seed,n)))
	b:=append([]byte(nil),h[:16]...); b[6]=(b[6]&0x0f)|0x50; b[8]=(b[8]&0x3f)|0x80
	x:=hex.EncodeToString(b); return x[:8]+"-"+x[8:12]+"-"+x[12:16]+"-"+x[16:20]+"-"+x[20:]
}
func connectionReuseDisabled(client *http.Client) bool {
	transport, ok := client.Transport.(*http.Transport)
	return ok && transport.DisableKeepAlives
}

func runOne(client *http.Client, base string, item scheduledRequest, fixtures []string, planned time.Time, ids map[string]identity, out chan<- result, c *counters, issued time.Time, seed string, lateThreshold time.Duration) {
	now:=time.Now(); late:=now.Sub(planned); if late<0 { late=0 }; if late>lateThreshold { atomic.AddInt64(&c.Late,1) }
	row:=result{Sequence:item.Sequence,RequestClass:item.RequestClass,DenialVariant:item.DenialVariant,TraceID:deterministicTrace(seed,item.Sequence),PlannedAt:planned.UTC().Format(time.RFC3339Nano),StartedAt:now.UTC().Format(time.RFC3339Nano),ArrivalLatenessMS:float64(late.Microseconds())/1000,Outcome:"failed"}
	req,want,err:=makeRequest(base,item,fixtures,ids,issued,seed)
	row.ExpectedStatus=want
	if err!=nil { row.Error=err.Error(); out<-row; return }
	start:=time.Now(); resp,err:=client.Do(req)
	if err!=nil {
		row.LatencyMS=float64(time.Since(start).Microseconds())/1000
		row.Error=err.Error()
		if ne,ok:=err.(interface{ Timeout() bool }); ok && ne.Timeout() { row.Outcome="timeout"; atomic.AddInt64(&c.TimedOut,1) } else { row.Outcome="transport_error" }
		row.FinishedAt=time.Now().UTC().Format(time.RFC3339Nano); out<-row; return
	}
	data,readErr:=io.ReadAll(resp.Body); _=resp.Body.Close()
	row.LatencyMS=float64(time.Since(start).Microseconds())/1000; row.HTTPStatus=resp.StatusCode
	row.RequestID=resp.Header.Get("X-Request-ID"); row.ConnectionHeader=resp.Header.Get("Connection"); row.RequestCloseRequested=req.Close; row.ConnectionReuseDisabled=connectionReuseDisabled(client); row.TraceIDEchoed=resp.Header.Get("X-Trace-ID")==req.Header.Get("X-Trace-ID")
	var payload map[string]any; _=json.Unmarshal(data,&payload)
	if value,ok:=payload["request_id"].(string); ok { row.ResponseRequestID=value }
	if value,ok:=payload["error"].(map[string]any); ok { if code,ok:=value["code"].(string); ok { row.ResponseErrorCode=code } }
	if value,ok:=payload["data"].(map[string]any); ok {
	 if valid,ok:=value["valid"].(bool); ok { row.PlanValid=&valid }
	 if id,ok:=value["job_id"].(string); ok { row.JobID=id }; if id,ok:=value["item_id"].(string); ok { row.ResourceID=id } else if id,ok:=value["id"].(string); ok { if item.RequestClass=="durable_job_admission" { row.JobID=id } else { row.ResourceID=id } }
	}
	sum:=sha256.Sum256(data); row.ResponseSHA256=hex.EncodeToString(sum[:])
	row.FinishedAt=time.Now().UTC().Format(time.RFC3339Nano)
	if readErr!=nil { row.Error=readErr.Error(); row.Outcome="read_error" } else if resp.StatusCode==want {
		row.Outcome="completed"; atomic.AddInt64(&c.Completed,1)
		if item.RequestClass=="expected_denial" { atomic.AddInt64(&c.ExpectedDenied,1) }
	} else if resp.StatusCode>=400 && resp.StatusCode<500 { row.Outcome="rejected"; atomic.AddInt64(&c.Rejected,1); row.Error=fmt.Sprintf("unexpected_status:%d:expected:%d",resp.StatusCode,want) } else { row.Error=fmt.Sprintf("unexpected_status:%d:expected:%d",resp.StatusCode,want) }
	out<-row
}
func dropReason(lateness, maxLateness time.Duration, slotAvailable bool) string {
	if lateness > maxLateness {
		return "dropped_late"
	}
	if !slotAvailable {
		return "dropped_concurrency"
	}
	return ""
}

func recordDrop(c *counters, reason string) {
	atomic.AddInt64(&c.Dropped, 1)
	switch reason {
	case "dropped_late":
		atomic.AddInt64(&c.DroppedLate, 1)
	case "dropped_concurrency":
		atomic.AddInt64(&c.DroppedConcurrency, 1)
	default:
		panic("unknown_drop_reason")
	}
}

func traceCounts(rows []result) (map[string]int, map[string]int, map[string]int) {
	httpStatusCounts := map[string]int{}
	responseErrorCodeCounts := map[string]int{}
	errorCounts := map[string]int{}
	for _, row := range rows {
		if row.HTTPStatus > 0 {
			httpStatusCounts[fmt.Sprint(row.HTTPStatus)]++
		}
		if row.ResponseErrorCode != "" {
			responseErrorCodeCounts[row.ResponseErrorCode]++
		}
		if row.Error != "" {
			errorCounts[row.Error]++
		}
	}
	return httpStatusCounts, responseErrorCodeCounts, errorCounts
}

func main() {
	schedulePath:=flag.String("schedule","","JSON schedule generated from the registered v0.1 spec")
	fixturesPath:=flag.String("fixtures","","JSON fixture file containing item_ids")
	baseURL:=flag.String("base-url","http://127.0.0.1:8080","candidate HTTP base URL")
	rps:=flag.Int("rate",100,"fixed open-loop arrival rate")
	concurrency:=flag.Int("concurrency",32,"maximum in-flight requests")
	timeout:=flag.Duration("timeout",2*time.Second,"per-request timeout")
	output:=flag.String("output","/evidence/open-loop","output directory")
	maxLate:=flag.Duration("max-lateness",250*time.Millisecond,"maximum tolerated scheduler lag before counting a drop")
	flag.Parse()
	if *schedulePath=="" || *fixturesPath=="" || *rps<=0 || *concurrency<=0 || *timeout<=0 { fmt.Fprintln(os.Stderr,"invalid_arguments"); os.Exit(2) }
	raw,err:=os.ReadFile(*schedulePath); if err!=nil { fatal(err) }
	var sf scheduleFile; if err=json.Unmarshal(raw,&sf); err!=nil { fatal(err) }
	if sf.RequestCount!=len(sf.Schedule) || sf.RequestCount==0 { fatal(errors.New("schedule_count_mismatch")) }
	fixtureRaw,err:=os.ReadFile(*fixturesPath); if err!=nil {fatal(err)}
	var ff fixtureFile; if err=json.Unmarshal(fixtureRaw,&ff); err!=nil {fatal(err)}
	if len(ff.IDs)==0 {fatal(errors.New("fixture_ids_empty"))}
	fixtures:=ff.IDs
	for i,item:=range sf.Schedule { if item.Sequence!=i { fatal(fmt.Errorf("schedule_sequence_not_contiguous:%d",i)) } }
	if err=os.MkdirAll(*output,0755); err!=nil { fatal(err) }
	issued:=time.Now(); ids:=identities(issued)
	transport:=&http.Transport{DisableKeepAlives:true,MaxIdleConns:0,MaxConnsPerHost:*concurrency}
	client:=&http.Client{Transport:transport,Timeout:*timeout}
	defer transport.CloseIdleConnections()
	var c counters; rows:=make(chan result,len(sf.Schedule)); slots:=make(chan struct{},*concurrency)
	started:=time.Now(); interval:=time.Second/time.Duration(*rps); lateThreshold:=interval
	for i,item:=range sf.Schedule {
		planned:=started.Add(time.Duration(i)*interval)
		delay:=time.Until(planned); if delay>0 { time.Sleep(delay) }
		atomic.AddInt64(&c.Offered,1)
		late:=time.Since(planned)
		if reason:=dropReason(late,*maxLate,true); reason!="" { atomic.AddInt64(&c.Late,1); recordDrop(&c,reason); rows<-result{Sequence:item.Sequence,RequestClass:item.RequestClass,DenialVariant:item.DenialVariant,TraceID:deterministicTrace(sf.Seed,item.Sequence),PlannedAt:planned.UTC().Format(time.RFC3339Nano),ArrivalLatenessMS:float64(late.Microseconds())/1000,Outcome:reason}; continue }
		select { case slots<-struct{}{}: atomic.AddInt64(&c.Admitted,1); go func(it scheduledRequest, at time.Time){ defer func(){<-slots}(); runOne(client,*baseURL,it,fixtures,at,ids,rows,&c,issued,sf.Seed,lateThreshold) }(item,planned)
		default: if late>lateThreshold { atomic.AddInt64(&c.Late,1) }; recordDrop(&c,"dropped_concurrency"); rows<-result{Sequence:item.Sequence,RequestClass:item.RequestClass,PlannedAt:planned.UTC().Format(time.RFC3339Nano),ArrivalLatenessMS:float64(late.Microseconds())/1000,Outcome:"dropped_concurrency"} }
	}
	for len(slots)>0 { time.Sleep(time.Millisecond) }
	finished:=time.Now(); close(rows)
	tracePath:=filepath.Join(*output,"raw_trace.jsonl"); f,err:=os.Create(tracePath); if err!=nil { fatal(err) }
	w:=bufio.NewWriter(f); all:=make([]result,0,len(sf.Schedule)); for row:=range rows { all=append(all,row) }
	sort.Slice(all,func(i,j int)bool{return all[i].Sequence<all[j].Sequence})
	httpStatusCounts, responseErrorCodeCounts, errorCounts := traceCounts(all)
	for _,row:=range all { b,_:=json.Marshal(row); _,_=w.Write(append(b,'\n')) }; if err=w.Flush(); err!=nil {fatal(err)}; if err=f.Close(); err!=nil {fatal(err)}
	trace,err:=os.ReadFile(tracePath); if err!=nil {fatal(err)}; digest:=sha256.Sum256(trace)
	s:=summary{SchemaVersion:1,Mode:"open_loop_fixed_arrival_no_coordinated_omission",TargetRPS:*rps,Concurrency:*concurrency,Seed:sf.Seed,StartedAt:started.UTC().Format(time.RFC3339Nano),FinishedAt:finished.UTC().Format(time.RFC3339Nano),DurationSeconds:finished.Sub(started).Seconds(),LateThresholdMS:float64(lateThreshold.Microseconds())/1000,MaxLatenessMS:float64((*maxLate).Microseconds())/1000,Counters:c,HTTPStatusCounts:httpStatusCounts,ResponseErrorCodeCounts:responseErrorCodeCounts,ErrorCounts:errorCounts,TraceFile:"raw_trace.jsonl",TraceSHA256:hex.EncodeToString(digest[:])}
	b,_:=json.MarshalIndent(s,"","  "); if err=os.WriteFile(filepath.Join(*output,"summary.json"),append(b,'\n'),0644); err!=nil {fatal(err)}
	fmt.Println(string(b))
	if c.Dropped>0 || c.TimedOut>0 || c.Rejected>0 || c.Completed!=c.Offered { os.Exit(1) }
}
func fatal(err error) { fmt.Fprintln(os.Stderr,err); os.Exit(1) }
