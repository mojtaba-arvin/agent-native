package storage

import "testing"

func TestParseProcStatHandlesParenthesesAndSpacesInCommand(t *testing.T) {
	// Fields after the final ')' begin at field 3; starttime is field 22.
	fields := "S 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 123456 20"
	token, state, err := parseProcStat("42 (worker ) with spaces) " + fields)
	if err != nil { t.Fatal(err) }
	if token != "123456" || state != 'S' {
		t.Fatalf("unexpected process stat: token=%q state=%q", token, state)
	}
}

func TestParseProcStatRejectsMissingOrInvalidStartToken(t *testing.T) {
	for _, value := range []string{"broken", "42 (worker) S 1", "42 (worker) S 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 nope"} {
		if _, _, err := parseProcStat(value); err == nil {
			t.Fatalf("expected invalid stat to fail: %q", value)
		}
	}
}

func TestCurrentProcessIdentityIsComplete(t *testing.T) {
	identity, err := CurrentProcessIdentity()
	if err != nil { t.Skipf("Linux proc identity unavailable in this test environment: %v", err) }
	if identity.HostID == "" || identity.PIDNamespaceID == "" || identity.BootID == "" || identity.PID < 1 || identity.StartToken == "" {
		t.Fatalf("incomplete process identity: %+v", identity)
	}
}
