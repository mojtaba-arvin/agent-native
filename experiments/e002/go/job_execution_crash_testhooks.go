//go:build e002test

package main

import (
	"os"
	"time"
)

// pauseGoSupervisorAfterPageForProcessCrashTest blocks only the dedicated
// e002test build, after a durable page commit, when the test marker is set.
func pauseGoSupervisorAfterPageForProcessCrashTest() {
	marker := os.Getenv("E002_GO_CRASH_PAUSE_MARKER")
	if marker == "" {
		return
	}
	if err := os.WriteFile(marker, []byte("page-committed"), 0o600); err != nil {
		panic("write Go process-crash marker")
	}
	for {
		time.Sleep(time.Minute)
	}
}
