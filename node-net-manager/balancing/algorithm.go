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

// Change this one selection when installing another worker algorithm.
var Control Controller = &Halo{}

// Selector holds the one algorithm used at the packet-selection point.
type Selector struct {
	algorithm Algorithm
}

func NewSelector(algorithm Algorithm) *Selector {
	return &Selector{algorithm: algorithm}
}

// Packet selection and incoming policy updates use the same worker object.
var Default = NewSelector(Control)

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
