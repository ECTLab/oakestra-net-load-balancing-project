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

// Selector holds the one algorithm used at the packet-selection point.
type Selector struct {
	algorithm Algorithm
}

func NewSelector(algorithm Algorithm) *Selector {
	return &Selector{algorithm: algorithm}
}

// The worker class embeds the existing Random destination choice.
var Default = NewSelector(Control)

func (s *Selector) Select(serviceIP netip.Addr, candidates []TableEntryCache.TableEntry) (int, bool) {
	if s == nil || s.algorithm == nil || len(candidates) == 0 {
		return 0, false
	}
	index := s.algorithm.Pick(serviceIP, candidates)
	return index, index >= 0 && index < len(candidates)
}
