// Package balancing keeps destination selection behind a small class contract.
package balancing

import (
	"NetManager/TableEntryCache"
	"context"
	"net/netip"
)

// Algorithm returns an index in the existing, read-only candidate list.
type Algorithm interface {
	Pick(serviceIP netip.Addr, candidates []TableEntryCache.TableEntry) int
}

// Report and Update reserve the worker's upward and downward contracts.
// Measurements and weights are deliberately not defined in this revision.
type Report struct{}
type Update struct{}

type Controller interface {
	Algorithm
	Run(context.Context, func(Report)) error
	Report() Report
	Apply(Update)
	SendToCluster(func(Report))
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

// Packet selection and the control loop use the same worker object.
var Default = NewSelector(Control)

func (s *Selector) Select(serviceIP netip.Addr, candidates []TableEntryCache.TableEntry) (int, bool) {
	if s == nil || s.algorithm == nil || len(candidates) == 0 {
		return 0, false
	}
	index := s.algorithm.Pick(serviceIP, candidates)
	return index, index >= 0 && index < len(candidates)
}
