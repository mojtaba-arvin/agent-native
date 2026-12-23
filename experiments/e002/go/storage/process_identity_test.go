package storage

import ("testing"; "os"; "path/filepath")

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


func TestInspectProcessIncarnationFailsClosedAndRecognizesExitReuseAndReboot(t *testing.T) {
	root := t.TempDir()
	expected := ProcessIdentity{HostID:"operator:host-a",PIDNamespaceID:"pid:[100]",BootID:"boot-a",PID:42,StartToken:"123456"}
	observer := ProcessIdentity{HostID:"operator:host-a",PIDNamespaceID:"pid:[100]",BootID:"boot-a",PID:99,StartToken:"999"}
	if got, err := InspectProcessIncarnation(root, expected, observer); err != nil || got != ProcessAbsent {
		t.Fatalf("missing proc entry should prove absence: got=%q err=%v", got, err)
	}
	if err := os.MkdirAll(filepath.Join(root,"42"),0700); err != nil { t.Fatal(err) }
	writeStat := func(state, token string) {
		t.Helper()
		fields := state+" 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 "+token+" 20"
		if err := os.WriteFile(filepath.Join(root,"42","stat"),[]byte("42 (worker process) "+fields),0600); err != nil { t.Fatal(err) }
	}
	writeStat("S","123456")
	if got, err := InspectProcessIncarnation(root, expected, observer); err != nil || got != ProcessStillLive {
		t.Fatalf("same process incarnation should remain live: got=%q err=%v", got, err)
	}
	writeStat("S","654321")
	if got, err := InspectProcessIncarnation(root, expected, observer); err != nil || got != ProcessPIDReused {
		t.Fatalf("different start token should prove PID reuse: got=%q err=%v", got, err)
	}
	writeStat("Z","123456")
	if got, err := InspectProcessIncarnation(root, expected, observer); err != nil || got != ProcessAbsent {
		t.Fatalf("zombie process should be treated as exited: got=%q err=%v", got, err)
	}
	rebooted := observer
	rebooted.BootID = "boot-b"
	rebooted.PIDNamespaceID = "pid:[200]"
	if got, err := InspectProcessIncarnation(root, expected, rebooted); err != nil || got != ProcessHostRebooted {
		t.Fatalf("operator-pinned same-host boot change should prove reboot: got=%q err=%v", got, err)
	}
	runtimeIdentity := expected
	runtimeIdentity.HostID = "runtime:host-a"
	runtimeObserver := rebooted
	runtimeObserver.HostID = "runtime:host-a"
	if _, err := InspectProcessIncarnation(root, runtimeIdentity, runtimeObserver); err == nil {
		t.Fatal("runtime-derived host identity must not prove reboot")
	}
	foreign := observer
	foreign.HostID = "host-b"
	if _, err := InspectProcessIncarnation(root, expected, foreign); err == nil {
		t.Fatal("foreign host must fail closed")
	}
	foreign = observer
	foreign.PIDNamespaceID = "pid:[200]"
	if _, err := InspectProcessIncarnation(root, expected, foreign); err == nil {
		t.Fatal("foreign PID namespace must fail closed")
	}
}
