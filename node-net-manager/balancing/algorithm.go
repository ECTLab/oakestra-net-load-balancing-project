// Package balancing provides one registered implementation per algorithm.
// Inputs are the existing translation-table entries; no wire model is added.
package balancing

import (
	"NetManager/TableEntryCache"
	"fmt"
	"net/netip"
	"sort"
	"sync"
)

// Algorithm chooses an index in candidates for a new flow. Candidates are
// read-only: implementations must not change their fields or order.
//
// Pick runs outside the registry lock. An implementation owns and protects
// its state. Key state by the candidates' JobName; Reset and Forget use that
// same key when the resolver refreshes or removes a job.
type Algorithm interface {
	Name() string
	Pick(serviceIP netip.Addr, candidates []TableEntryCache.TableEntry) int
	Reset(jobName string)
	Forget(jobName string)
}

var (
	registryMu sync.RWMutex
	registry   = make(map[string]Algorithm)
	active     Algorithm
)

// Register is called by an algorithm's init function. Names must be unique.
func Register(algorithm Algorithm) {
	if algorithm == nil || algorithm.Name() == "" {
		panic("balancing: an algorithm needs a name")
	}
	registryMu.Lock()
	defer registryMu.Unlock()
	name := algorithm.Name()
	if _, exists := registry[name]; exists {
		panic("balancing: two algorithms registered as " + name)
	}
	registry[name] = algorithm
}

// Configure selects the process-wide algorithm at daemon startup. Per-service
// selection needs a future wire contract; it is not inferred from IP type.
func Configure(name string) error {
	if name == "" {
		name = "random"
	}
	registryMu.Lock()
	defer registryMu.Unlock()
	algorithm, exists := registry[name]
	if !exists {
		return fmt.Errorf("balancing: unknown algorithm %q", name)
	}
	active = algorithm
	return nil
}

func current() Algorithm {
	registryMu.RLock()
	defer registryMu.RUnlock()
	if active != nil {
		return active
	}
	return registry["random"]
}

// ActiveName is useful in the daemon's startup log.
func ActiveName() string { return current().Name() }

// Select calls the algorithm only at the new-flow selection boundary. A bad
// result rejects the selection instead of choosing a different destination.
func Select(serviceIP netip.Addr, candidates []TableEntryCache.TableEntry) (int, bool) {
	if len(candidates) == 0 {
		return 0, false
	}
	index := current().Pick(serviceIP, candidates)
	return index, index >= 0 && index < len(candidates)
}

// Names returns registered names in a stable order for diagnostics and tests.
func Names() []string {
	registryMu.RLock()
	defer registryMu.RUnlock()
	names := make([]string, 0, len(registry))
	for name := range registry {
		names = append(names, name)
	}
	sort.Strings(names)
	return names
}

func algorithms() []Algorithm {
	registryMu.RLock()
	defer registryMu.RUnlock()
	all := make([]Algorithm, 0, len(registry))
	for _, algorithm := range registry {
		all = append(all, algorithm)
	}
	return all
}

// Reset and Forget call implementations without holding the registry lock.
func Reset(jobName string) {
	for _, algorithm := range algorithms() {
		algorithm.Reset(jobName)
	}
}

func Forget(jobName string) {
	for _, algorithm := range algorithms() {
		algorithm.Forget(jobName)
	}
}
