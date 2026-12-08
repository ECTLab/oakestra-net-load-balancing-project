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

// SourceAlgorithm optionally keeps one weight row per calling instance.
// Random and existing Algorithm implementations retain the original contract.
type SourceAlgorithm interface {
	PickForSource(sourceIP, serviceIP netip.Addr, candidates []TableEntryCache.TableEntry) int
}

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
	return s.SelectForSource(netip.Addr{}, serviceIP, candidates)
}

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
