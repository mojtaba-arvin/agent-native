//go:build e002test

package main

import (
	"os"
	"strconv"
	"strings"
	"time"
)

// pauseGoSupervisorAfterPageForProcessCrashTest blocks only the dedicated
// e002test build, after a durable page commit, when the test marker is set.
// A persistent counter lets the candidate-neutral executor induce a bounded
// number of crashes across process restarts without changing production code.
func pauseGoSupervisorAfterPageForProcessCrashTest() {
	marker := os.Getenv("E002_GO_CRASH_PAUSE_MARKER")
	if marker == "" {
		return
	}
	lockPath := marker + ".lock"
	for {
		err := os.Mkdir(lockPath, 0o700)
		if err == nil {
			break
		}
		if !os.IsExist(err) {
			panic("create Go process-crash marker lock")
		}
		time.Sleep(5 * time.Millisecond)
	}
	countPath := marker + ".count"
	raw, err := os.ReadFile(countPath)
	if err != nil && !os.IsNotExist(err) {
		_ = os.Remove(lockPath)
		panic("read Go process-crash marker count")
	}
	count, _ := strconv.Atoi(strings.TrimSpace(string(raw)))
	count++
	if err := os.WriteFile(countPath, []byte(strconv.Itoa(count)), 0o600); err != nil {
		_ = os.Remove(lockPath)
		panic("write Go process-crash marker count")
	}
	if err := os.WriteFile(marker, []byte("page-committed:"+strconv.Itoa(count)), 0o600); err != nil {
		_ = os.Remove(lockPath)
		panic("write Go process-crash marker")
	}
	if err := os.Remove(lockPath); err != nil {
		panic("remove Go process-crash marker lock")
	}

	limit, _ := strconv.Atoi(os.Getenv("E002_CRASH_PAUSE_LIMIT"))
	if limit > 0 && count > limit {
		return
	}
	for {
		time.Sleep(time.Minute)
	}
}
