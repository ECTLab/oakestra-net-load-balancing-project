// The switch between algorithms, edge level.
//
// Where it runs: in the NetManager process on every worker node.
// Used for: holding the one algorithm that the worker uses (Default, now HALO).
// mqtt/Balancing.go gives it the new weights, and proxy/Datapath.go asks it for
// the destination of each new flow.

// Package balancing keeps destination selection behind a small class contract.
package balancing

import (
	"NetManager/TableEntryCache"
	"net/netip"
)

// Algorithm returns an index in the existing, read-only candidate list.
type Algorithm interface {
	Pick(serviceIP netip.Addr, candidates []TableEntryCache.TableEntry) int
}

// SourceAlgorithm optionally keeps one weight row per calling instance.
// Random and existing Algorithm implementations retain the original contract.
type SourceAlgorithm interface {
	PickForSource(sourceIP, serviceIP netip.Addr, candidates []TableEntryCache.TableEntry) int
}

// Controller combines destination selection with incoming policy updates.
// Algorithms that do not use weights may ignore Apply, as Random does.
type Controller interface {
	Algorithm
	Apply(Update)
}

// Selector holds the one algorithm used at the packet-selection point.
type Selector struct {
	algorithm Algorithm
}

func NewSelector(algorithm Algorithm) *Selector {
	return &Selector{algorithm: algorithm}
}

// Change this startup binding to select a worker policy for both entry points.
var Default = NewSelector(&Halo{})

// Apply forwards a received snapshot to the same policy used for selection.
func (s *Selector) Apply(update Update) {
	if s == nil {
		return
	}
	if controller, ok := s.algorithm.(Controller); ok {
		controller.Apply(update)
	}
}

// Select is the legacy entry point for algorithms that do not need a caller IP.
func (s *Selector) Select(serviceIP netip.Addr, candidates []TableEntryCache.TableEntry) (int, bool) {
	return s.SelectForSource(netip.Addr{}, serviceIP, candidates)
}

// SelectForSource dispatches source-aware algorithms without changing the packet
// loop. A negative/out-of-range index means no usable destination was selected.
func (s *Selector) SelectForSource(sourceIP, serviceIP netip.Addr, candidates []TableEntryCache.TableEntry) (int, bool) {
	if s == nil || s.algorithm == nil || len(candidates) == 0 {
		return 0, false
	}
	var index int
	if algorithm, ok := s.algorithm.(SourceAlgorithm); ok {
		index = algorithm.PickForSource(sourceIP, serviceIP, candidates)
	} else {
		index = s.algorithm.Pick(serviceIP, candidates)
	}
	return index, index >= 0 && index < len(candidates)
}
