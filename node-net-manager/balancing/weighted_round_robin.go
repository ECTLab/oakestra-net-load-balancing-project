// Weighted round robin (WRR), edge level: a comparison algorithm, not active by
// default.
//
// Where it runs: in the calling service of the comparison tests. NetManager uses
// it only if it is set as Default in algorithm.go.
// Used for: giving instances turns in proportion to fixed weights (Configure).

package balancing

// Reference: NGINX release-1.28.0, ngx_http_upstream_get_round_robin_peer.
// https://github.com/nginx/nginx/blob/release-1.28.0/src/http/ngx_http_upstream_round_robin.c

import (
	"NetManager/TableEntryCache"
	"errors"
	"math"
	"net/netip"
	"sync"
)

// WeightedRoundRobin implements NGINX's smooth weighted round-robin recurrence.
// Static weights are explicit. Upstream HALO decisions are intentionally ignored.
// Configure before use, or leave weights unset to obtain equal-weight rotation.
type WeightedRoundRobin struct {
	mu       sync.Mutex
	weights  map[string]map[string]float64
	services map[string]*smoothRoundRobinState
}

type smoothRoundRobinState struct {
	signature string
	current   []float64
}

var _ Controller = (*WeightedRoundRobin)(nil)

// Apply ignores upstream policies; Configure supplies this baseline's weights.
func (*WeightedRoundRobin) Apply(Update) {}

// Configure reuses the existing Weight DTO's namespace/instance addresses. ID
// is informational here. A zero disables a replica; an omitted endpoint has
// weight one. Static baseline weights are never read from HALO Apply updates.
func (algorithm *WeightedRoundRobin) Configure(service string, serviceIP netip.Addr, weights []Weight) error {
	if algorithm == nil || service == "" || !serviceIP.IsValid() {
		return errors.New("invalid service identity")
	}
	configuredWeights := make(map[string]float64, len(weights))
	for _, item := range weights {
		namespace, namespaceError := netip.ParseAddr(item.NamespaceIP)
		instance, instanceError := netip.ParseAddr(item.InstanceIP)
		key, valid := endpointKey(namespace, instance)
		if namespaceError != nil || instanceError != nil || !valid {
			return errors.New("static weight requires existing namespace and instance addresses")
		}
		value := item.Weight
		if math.IsNaN(value) || math.IsInf(value, 0) || value < 0 {
			return errors.New("weights must be finite and nonnegative")
		}
		if _, duplicate := configuredWeights[key]; duplicate {
			return errors.New("duplicate static destination weight")
		}
		configuredWeights[key] = value
	}
	key := service + "|" + serviceIP.Unmap().String()
	algorithm.mu.Lock()
	defer algorithm.mu.Unlock()
	if algorithm.weights == nil {
		algorithm.weights = make(map[string]map[string]float64)
	}
	// A repeated configuration is a refresh, not a reason to restart the cycle.
	previous, exists := algorithm.weights[key]
	same := exists && len(previous) == len(configuredWeights)
	for instance, value := range configuredWeights {
		old, ok := previous[instance]
		same = same && ok && old == value
	}
	algorithm.weights[key] = configuredWeights
	if !same {
		delete(algorithm.services, key)
	}
	return nil
}

// Pick performs one smooth-WRR step: add weights, select the largest score and
// subtract the total from that winner. It returns the original candidate index.
func (algorithm *WeightedRoundRobin) Pick(serviceIP netip.Addr, candidates []TableEntryCache.TableEntry) int {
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
		algorithm.services = make(map[string]*smoothRoundRobinState)
	}
	signature := replicaSignature(replicas)
	state := algorithm.services[key]
	if state == nil || state.signature != signature {
		state = &smoothRoundRobinState{signature: signature, current: make([]float64, len(replicas))}
		algorithm.services[key] = state
	}
	weights := make([]float64, len(replicas))
	maximum := 0.0
	for index, replica := range replicas {
		weight, configured := algorithm.weights[key][replica.endpoint]
		if !configured {
			weight = 1
		}
		weights[index] = weight
		maximum = math.Max(maximum, weight)
	}
	if maximum == 0 {
		return -1
	}
	winner, total := -1, 0.0
	scale := 1.0
	if maximum > math.MaxFloat64/(4*float64(len(replicas))) {
		scale = maximum
	}
	for index, weight := range weights {
		// Ordinary integer configurations retain NGINX's exact arithmetic trace.
		// Only near-overflow inputs need common scaling (with float precision).
		weight /= scale
		if weight == 0 {
			continue
		}
		state.current[index] += weight
		total += weight
		if winner < 0 || state.current[index] > state.current[winner] {
			winner = index
		}
	}
	state.current[winner] -= total
	return replicas[winner].index
}

// Reset clears one rotation's scores while retaining its configured weights.
func (algorithm *WeightedRoundRobin) Reset(service string, serviceIP netip.Addr) {
	if algorithm == nil {
		return
	}
	algorithm.mu.Lock()
	defer algorithm.mu.Unlock()
	delete(algorithm.services, service+"|"+serviceIP.Unmap().String())
}
