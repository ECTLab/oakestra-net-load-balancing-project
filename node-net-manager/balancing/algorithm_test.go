package balancing

import (
	"NetManager/TableEntryCache"
	"net/netip"
	"sync"
	"testing"
)

type testAlgorithm struct {
	name  string
	index int
}

func (a *testAlgorithm) Name() string { return a.name }
func (a *testAlgorithm) Pick(netip.Addr, []TableEntryCache.TableEntry) int {
	return a.index
}
func (*testAlgorithm) Reset(string)  { _ = Names() }
func (*testAlgorithm) Forget(string) { _ = Names() }

func installTestAlgorithm(t *testing.T, algorithm Algorithm) {
	t.Helper()
	Register(algorithm)
	t.Cleanup(func() {
		_ = Configure("")
		registryMu.Lock()
		delete(registry, algorithm.Name())
		registryMu.Unlock()
	})
}

func TestRegistryRejectsDuplicateAndUnknownNames(t *testing.T) {
	a := &testAlgorithm{name: "test-duplicate"}
	installTestAlgorithm(t, a)
	func() {
		defer func() {
			if recover() == nil {
				t.Error("duplicate registration did not fail")
			}
		}()
		Register(a)
	}()
	if err := Configure("not-registered"); err == nil {
		t.Error("an unknown name silently selected another algorithm")
	}
}

func TestInvalidSelectionIsRejected(t *testing.T) {
	a := &testAlgorithm{name: "test-index", index: 2}
	installTestAlgorithm(t, a)
	if err := Configure(a.Name()); err != nil {
		t.Fatal(err)
	}
	entries := []TableEntryCache.TableEntry{{JobName: "job"}}
	if _, ok := Select(netip.MustParseAddr("10.30.1.1"), entries); ok {
		t.Error("an out-of-range result was accepted")
	}
	if _, ok := Select(netip.Addr{}, nil); ok {
		t.Error("empty candidates were accepted")
	}
	// These callbacks call Names: holding the registry lock across a plugin
	// callback would deadlock this lifecycle operation.
	Reset("job")
	Forget("job")
}

func TestDefaultRandomIsSafeForConcurrentReplay(t *testing.T) {
	if err := Configure(""); err != nil {
		t.Fatal(err)
	}
	entries := make([]TableEntryCache.TableEntry, 3)
	var workers sync.WaitGroup
	for range 16 {
		workers.Add(1)
		go func() {
			defer workers.Done()
			for range 100 {
				index, ok := Select(netip.MustParseAddr("10.30.1.1"), entries)
				if !ok || index < 0 || index >= len(entries) {
					t.Error("random returned an invalid index")
				}
			}
		}()
	}
	workers.Wait()
}

// A short, deterministic entry point for practicing F11/F10 on the actual
// default class without creating a service, a socket or many goroutines.
func TestDefaultSingleReplica(t *testing.T) {
	if err := Configure(""); err != nil {
		t.Fatal(err)
	}
	entries := []TableEntryCache.TableEntry{{JobName: "example", Instancenumber: 4}}
	index, ok := Select(netip.MustParseAddr("10.30.1.1"), entries)
	if !ok || index != 0 {
		t.Fatalf("single replica: index=%d, ok=%v", index, ok)
	}
}
