package main

import "testing"

func TestGoExecutionRegistryUsesExactGeneration(t *testing.T) {
	supervisor := &goJobExecutionSupervisor{
		active: make(map[string]*runningGoExecution),
	}
	generationOne := &runningGoExecution{
		tenantID: "tenant-a",
		jobID: "job-a",
		executionGen: 1,
	}
	generationTwo := &runningGoExecution{
		tenantID: "tenant-a",
		jobID: "job-a",
		executionGen: 2,
	}

	if !supervisor.register(generationOne) || !supervisor.register(generationTwo) {
		t.Fatal("distinct execution generations must have distinct registry keys")
	}
	if got := supervisor.resolve("tenant-a", "job-a", 1); got != generationOne {
		t.Fatalf("generation 1 resolved to %p, want %p", got, generationOne)
	}
	if got := supervisor.resolve("tenant-a", "job-a", 2); got != generationTwo {
		t.Fatalf("generation 2 resolved to %p, want %p", got, generationTwo)
	}
	if got := supervisor.resolve("tenant-a", "job-a", 7); got != nil {
		t.Fatalf("stale generation resolved to %p, want nil", got)
	}

	supervisor.unregister(generationOne)
	if got := supervisor.resolve("tenant-a", "job-a", 1); got != nil {
		t.Fatalf("unregistered generation 1 resolved to %p", got)
	}
	if got := supervisor.resolve("tenant-a", "job-a", 2); got != generationTwo {
		t.Fatalf("unregistering generation 1 removed generation 2: got %p", got)
	}
}

func TestGoExecutionRegistryRejectsInvalidOrDuplicateGeneration(t *testing.T) {
	supervisor := &goJobExecutionSupervisor{
		active: make(map[string]*runningGoExecution),
	}
	invalid := &runningGoExecution{tenantID: "tenant-a", jobID: "job-a", executionGen: 0}
	if supervisor.register(invalid) {
		t.Fatal("generation zero must not be registered")
	}
	execution := &runningGoExecution{tenantID: "tenant-a", jobID: "job-a", executionGen: 4}
	if !supervisor.register(execution) {
		t.Fatal("first generation registration failed")
	}
	if supervisor.register(execution) {
		t.Fatal("duplicate generation registration succeeded")
	}
}
