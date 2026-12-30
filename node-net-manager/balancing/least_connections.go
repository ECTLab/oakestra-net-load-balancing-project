// Least connections (LC), edge level: a comparison algorithm, not active by
// default.
//
// Where it runs: in the calling service of the comparison tests, which reports
// when each connection ends. NetManager cannot use it without that report.
// Used for: sending a new connection to the instance with the fewest open ones.

package balancing

// Reference: NGINX release-1.28.0, ngx_http_upstream_get_least_conn_peer.
// https://github.com/nginx/nginx/blob/release-1.28.0/src/http/modules/ngx_http_upstream_least_conn_module.c
// This is unweighted LC with rotating ties, not NGINX's weighted health/retry code.

import (
	"NetManager/TableEntryCache"
	"errors"
	"net/netip"
	"sync"
)

// LeastConnections owns the upstream connections admitted by this selector.
// Acquire reserves a slot before dialing; Release runs on failed dial or FULL
// connection closure. The first TCP FIN is only a half-close.
//
// The native API is Acquire/Release. The original packet loop additionally
// needs OnDispatch to retain the lease until actual closure. Without that
// lifecycle adapter Pick fails closed, rather than leaking untracked counts.
type LeastConnections struct {
	OnDispatch func(*ConnectionLease) error // Configure once before concurrent use.
	mu         sync.Mutex
	services   map[string]*leastConnectionState
}

type leastConnectionState struct {
	counts map[string]uint64
	next   int
}

// ConnectionLease is one connection, including its connecting phase. Multiple
// requests on the same keepalive connection do not acquire additional leases.
type ConnectionLease struct {
	Index     int
	ServiceIP netip.Addr
	Replica   TableEntryCache.TableEntry
	owner     *LeastConnections
	service   string
	replica   string
	released  *bool // Shared by handle copies; protected by owner.mu.
}

var _ Controller = (*LeastConnections)(nil)

// Apply ignores upstream weights; LC learns only from real connection lifetimes.
func (*LeastConnections) Apply(Update) {}

// Acquire atomically selects a minimum-count replica and reserves its connection.
// Call Release on failed dial or full closure, even after membership changes.
func (algorithm *LeastConnections) Acquire(serviceIP netip.Addr, candidates []TableEntryCache.TableEntry) (*ConnectionLease, error) {
	if algorithm == nil {
		return nil, errors.New("nil least-connections selector")
	}
	replicas, key := orderedReplicas(serviceIP, candidates)
	if len(replicas) == 0 {
		return nil, errors.New("invalid least-connections candidates")
	}
	algorithm.mu.Lock()
	defer algorithm.mu.Unlock()
	if algorithm.services == nil {
		algorithm.services = make(map[string]*leastConnectionState)
	}
	state := algorithm.services[key]
	if state == nil {
		state = &leastConnectionState{counts: make(map[string]uint64)}
		algorithm.services[key] = state
	}
	start := state.next % len(replicas)
	winner := start
	for offset := range replicas {
		index := (start + offset) % len(replicas)
		if state.counts[replicas[index].id] < state.counts[replicas[winner].id] {
			winner = index
		}
	}
	replica := replicas[winner]
	// Selection/reservation share a lock: simultaneous dials cannot all choose
	// the same stale zero. A lease remains valid across membership changes.
	state.counts[replica.id]++
	state.next = (winner + 1) % len(replicas)
	return &ConnectionLease{Index: replica.index, ServiceIP: serviceIP, Replica: candidates[replica.index],
		owner: algorithm, service: key, replica: replica.id, released: new(bool)}, nil
}

// Release decrements the lease's original replica once; foreign/reused handles fail.
func (algorithm *LeastConnections) Release(lease *ConnectionLease) error {
	if lease == nil || algorithm == nil || lease.owner != algorithm || lease.released == nil {
		return errors.New("foreign connection lease")
	}
	algorithm.mu.Lock()
	defer algorithm.mu.Unlock()
	if *lease.released {
		return errors.New("connection lease already released")
	}
	*lease.released = true
	state := algorithm.services[lease.service]
	state.counts[lease.replica]--
	if state.counts[lease.replica] == 0 {
		delete(state.counts, lease.replica)
	}
	return nil
}

// Pick adapts Acquire to the existing selector only when OnDispatch retains the
// lease for real closure. A failed/panicking adapter releases that reservation.
func (algorithm *LeastConnections) Pick(serviceIP netip.Addr, candidates []TableEntryCache.TableEntry) (chosen int) {
	chosen = -1
	if algorithm == nil || algorithm.OnDispatch == nil {
		return
	}
	lease, err := algorithm.Acquire(serviceIP, candidates)
	if err != nil {
		return
	}
	defer func() {
		if recover() != nil {
			_ = algorithm.Release(lease)
			chosen = -1
		}
	}()
	if err = algorithm.OnDispatch(lease); err != nil {
		_ = algorithm.Release(lease)
		return
	}
	return lease.Index
}

// Reset forgets an idle service; active leases must finish before it can reset.
func (algorithm *LeastConnections) Reset(service string, serviceIP netip.Addr) error {
	if algorithm == nil {
		return errors.New("nil least-connections selector")
	}
	algorithm.mu.Lock()
	defer algorithm.mu.Unlock()
	key := service + "|" + serviceIP.Unmap().String()
	if state := algorithm.services[key]; state != nil && len(state.counts) != 0 {
		return errors.New("upstream connections are still active")
	}
	delete(algorithm.services, key)
	return nil
}
