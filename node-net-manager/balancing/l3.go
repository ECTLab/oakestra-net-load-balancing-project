// L3, edge level: a comparison algorithm, not active by default.
//
// Where it runs: in the calling service of the comparison tests. NetManager can
// use it only together with algorithms/l3.py, which calculates the weights.
// Used for: picking a random instance, in proportion to those weights.

package balancing

// Reference: L3, Middleware 2024, weighted backend routing; the paper's
// Algorithms 1/2 are implemented by algorithms/l3.py in the cluster manager.
// https://mostafaei.bitbucket.io/Publications/L3-Middleware24.pdf
// https://github.com/oliviermichaelis/l3/tree/ea5e3ea2e559705fbed33b0ed921323fd3732062

import (
	"NetManager/TableEntryCache"
	"errors"
	"log"
	"math"
	"math/rand/v2"
	"net/netip"
	"strings"
	"sync"
	"time"
)

const (
	l3PolicyLifetimeSeconds = 60
	l3ClockSkewSeconds      = 2
)

// L3 is the data-plane weighted-random sampler. The cluster L3 controller
// calculates the weights; this class does not recompute them from TCP flows.
// Only l3:-prefixed epochs are accepted, so a HALO snapshot cannot silently turn
// a comparison run into a hybrid algorithm. Existing Update/Weight DTOs are used.
type L3 struct {
	mu        sync.Mutex
	epoch     string
	sequence  uint64
	generated float64
	expires   float64
	retired   map[string]float64
	rows      map[string]map[string]float64
	draw      func() float64 // Nil uses Go's concurrent-safe random generator.
}

var _ Controller = (*L3)(nil)

// Apply is the existing controller callback; Install returns validation errors.
func (algorithm *L3) Apply(update Update) {
	if err := algorithm.Install(update); err != nil {
		log.Printf("L3 rejected policy: %v", err)
	}
}

// l3Address validates one address under the current IPv4 semantic-route contract.
func l3Address(value string) (netip.Addr, bool) {
	address, err := netip.ParseAddr(value)
	address = address.Unmap()
	return address, err == nil && address.Is4() && !address.IsUnspecified() && !address.IsMulticast()
}

// Install validates and copies a complete snapshot before replacing live state.
// A malformed update leaves the previous policy intact until its own expiry.
func (algorithm *L3) Install(update Update) error {
	if algorithm == nil {
		return errors.New("nil L3 controller")
	}
	now := float64(time.Now().UnixNano()) / 1e9
	if update.Schema != 1 || !strings.HasPrefix(update.Epoch, "l3:") || len(update.Epoch) <= 3 || len(update.Epoch) > 128 ||
		update.Sequence == 0 || math.IsNaN(update.GeneratedAt) || math.IsInf(update.GeneratedAt, 0) ||
		math.IsNaN(update.ValidUntil) || math.IsInf(update.ValidUntil, 0) ||
		update.GeneratedAt <= 0 || update.GeneratedAt > now+l3ClockSkewSeconds || update.ValidUntil <= now ||
		update.ValidUntil <= update.GeneratedAt || update.ValidUntil-update.GeneratedAt > l3PolicyLifetimeSeconds {
		return errors.New("invalid or expired L3 snapshot envelope")
	}
	rows := make(map[string]map[string]float64, len(update.Rows))
	for _, row := range update.Rows {
		serviceIP, valid := l3Address(row.ServiceIP)
		if !valid || row.Service == "" || row.SourceIP != "" || row.Status != "l3" {
			return errors.New("L3 requires cluster-wide service rows")
		}
		key := row.Service + "|" + serviceIP.String()
		if _, duplicate := rows[key]; duplicate {
			return errors.New("duplicate L3 service row")
		}
		weights := make(map[string]float64, len(row.Weights))
		total := 0.0
		for _, item := range row.Weights {
			namespace, validNamespace := l3Address(item.NamespaceIP)
			instance, validInstance := l3Address(item.InstanceIP)
			if item.ID == "" || !validNamespace || !validInstance || math.IsNaN(item.Weight) || math.IsInf(item.Weight, 0) || item.Weight < 0 {
				return errors.New("invalid L3 destination weight")
			}
			identity := namespace.String() + "|" + instance.String()
			if _, duplicate := weights[identity]; duplicate {
				return errors.New("duplicate L3 destination")
			}
			weights[identity] = item.Weight
			total += item.Weight
		}
		if len(weights) == 0 || math.Abs(total-1) > 1e-8 {
			return errors.New("L3 destination shares must sum to one")
		}
		rows[key] = weights
	}
	algorithm.mu.Lock()
	defer algorithm.mu.Unlock()
	for epoch, expiry := range algorithm.retired {
		if expiry <= now {
			delete(algorithm.retired, epoch)
		}
	}
	if algorithm.retired[update.Epoch] > now || update.GeneratedAt < algorithm.generated ||
		(update.Epoch == algorithm.epoch && update.Sequence <= algorithm.sequence) ||
		(update.Epoch != algorithm.epoch && algorithm.epoch != "" && update.GeneratedAt <= algorithm.generated) {
		return errors.New("old or repeated L3 snapshot")
	}
	if algorithm.epoch != "" && update.Epoch != algorithm.epoch {
		if len(algorithm.retired) >= 128 {
			return errors.New("too many L3 controller restarts")
		}
		if algorithm.retired == nil {
			algorithm.retired = make(map[string]float64)
		}
		// Retain the old epoch while any queued policy it sent could still be valid.
		algorithm.retired[algorithm.epoch] = now + l3PolicyLifetimeSeconds + l3ClockSkewSeconds
	}
	algorithm.epoch, algorithm.sequence = update.Epoch, update.Sequence
	algorithm.generated, algorithm.expires = update.GeneratedAt, update.ValidUntil
	algorithm.rows = rows
	return nil
}

// Pick draws one weighted-random candidate from the current unexpired snapshot.
// Its result is a caller-slice index; it never measures latency or updates weights.
func (algorithm *L3) Pick(serviceIP netip.Addr, candidates []TableEntryCache.TableEntry) int {
	if algorithm == nil {
		return -1
	}
	replicas, key := orderedReplicas(serviceIP, candidates)
	if len(replicas) == 0 {
		return -1
	}
	algorithm.mu.Lock()
	defer algorithm.mu.Unlock()
	if float64(time.Now().UnixNano())/1e9 >= algorithm.expires {
		return -1
	}
	row := algorithm.rows[key]
	weights := make([]float64, len(replicas))
	total := 0.0
	for index, replica := range replicas {
		entry := &candidates[replica.index]
		namespace, _ := TableEntryCache.AddrFromIP(entry.Nsip)
		instance := TableEntryCache.InstanceAddrsOf(entry).V4
		weights[index] = row[namespace.String()+"|"+instance.String()]
		total += weights[index]
	}
	if total <= 0 {
		return -1
	}
	draw := rand.Float64()
	if algorithm.draw != nil {
		draw = algorithm.draw()
	}
	if math.IsNaN(draw) || draw < 0 || draw >= 1 {
		return -1
	}
	target := draw * total
	cumulative, last := 0.0, -1
	for index, weight := range weights {
		if weight <= 0 {
			continue
		}
		last = replicas[index].index
		cumulative += weight
		if target < cumulative {
			return last
		}
	}
	return last // Floating-point endpoint rounding only; never a random fallback.
}
