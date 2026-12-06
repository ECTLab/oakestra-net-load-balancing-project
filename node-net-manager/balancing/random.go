package balancing

import (
	"NetManager/TableEntryCache"
	"math/rand/v2"
	"net/netip"
)

// Random keeps the daemon's existing uniform-random destination choice.
type Random struct{}

func init() { Register(&Random{}) }

func (*Random) Name() string { return "random" }

func (*Random) Pick(_ netip.Addr, candidates []TableEntryCache.TableEntry) int {
	return rand.IntN(len(candidates))
}

func (*Random) Reset(string)  {}
func (*Random) Forget(string) {}
