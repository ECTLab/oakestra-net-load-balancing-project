package balancing

import (
	"NetManager/TableEntryCache"
	"math/rand/v2"
	"net/netip"
)

// Random keeps the daemon's existing uniform-random destination choice.
type Random struct{}

func (*Random) Pick(_ netip.Addr, candidates []TableEntryCache.TableEntry) int {
	return rand.IntN(len(candidates))
}
