// Round robin (RR), edge level: a comparison algorithm, not active by default.
//
// Where it runs: in the calling service of the comparison tests. NetManager uses
// it only if it is set as Default in algorithm.go.
// Used for: giving every instance its turn, without looking at load or delay.

package balancing

// Reference: the equal round-robin policy described by NGINX. This class uses
// a plain cursor; NGINX's weighted recurrence is in weighted_round_robin.go.
// https://nginx.org/en/docs/http/load_balancing.html

import (
	"NetManager/TableEntryCache"
	"net/netip"
	"sync"
)

// RoundRobin rotates over current replicas, ordered by registered instance ID.
// It ignores HALO policies: selecting RR must not secretly use HALO weights.
type RoundRobin struct {
	mu       sync.Mutex
	services map[string]*roundRobinCursor
}

type roundRobinCursor struct {
	signature string
	next      int
}

var _ Controller = (*RoundRobin)(nil)

// Apply ignores policy messages because RR depends only on current membership.
func (*RoundRobin) Apply(Update) {}

// Pick advances one service's cursor and returns an index in the caller's slice.
// The mutex makes cursor advancement atomic across simultaneous new flows.
func (algorithm *RoundRobin) Pick(serviceIP netip.Addr, candidates []TableEntryCache.TableEntry) int {
	if algorithm == nil {
		return -1
	}
	replicas, key := orderedReplicas(serviceIP, candidates)
	if len(replicas) == 0 {
		return -1
	}
	algorithm.mu.Lock()
	defer algorithm.mu.Unlock()
	if algorithm.services == nil {
		algorithm.services = make(map[string]*roundRobinCursor)
	}
	state := algorithm.services[key]
	signature := replicaSignature(replicas)
	if state == nil || state.signature != signature {
		state = &roundRobinCursor{signature: signature}
		algorithm.services[key] = state
	}
	chosen := replicas[state.next%len(replicas)].index
	state.next = (state.next + 1) % len(replicas)
	return chosen
}

// Reset restarts only the given service's rotation.
func (algorithm *RoundRobin) Reset(service string, serviceIP netip.Addr) {
	if algorithm == nil {
		return
	}
	algorithm.mu.Lock()
	defer algorithm.mu.Unlock()
	delete(algorithm.services, service+"|"+serviceIP.Unmap().String())
}
