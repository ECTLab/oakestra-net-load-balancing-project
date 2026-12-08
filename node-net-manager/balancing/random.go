package balancing

import (
	"NetManager/TableEntryCache"
	"math/rand/v2"
	"net/netip"
)

// Random keeps the daemon's existing uniform-random destination choice.
type Random struct{}

// Pick returns no destination for an empty list, including direct class calls.
func (*Random) Pick(_ netip.Addr, candidates []TableEntryCache.TableEntry) int {
	if len(candidates) == 0 {
		return -1
	}
	return rand.IntN(len(candidates))
}

// Apply intentionally ignores weights: selecting Random keeps uniform choice.
func (*Random) Apply(Update) {}
