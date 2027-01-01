// HALO, edge level: the active algorithm.
//
// Where it runs: in the NetManager process on every worker node.
// Used for: choosing an instance for each new flow, in proportion to the weights
// that the cluster manager sent. The flow then stays on that instance.

package balancing

import (
	"NetManager/TableEntryCache"
	"errors"
	"fmt"
	"log"
	"math"
	"math/rand/v2"
	"net/netip"
	"slices"
	"sort"
	"strings"
	"sync"
	"time"
)

// -----------------------------------------------------------------------------
// Policy state and configuration
// -----------------------------------------------------------------------------

type weightedRow struct {
	row         WeightRow
	scores      []float64
	byNamespace map[netip.Addr]int
}

// Halo installs cluster policies and selects destinations with smooth WRR.
// Telemetry is collected only by NodeEngine in the Core project. The L3
// datapath selects once per new flow; established connections remain pinned.
type Halo struct {
	mu          sync.Mutex
	rows        map[string]*weightedRow
	managed     map[string]bool // Service name + VIP; a reused VIP is a new service.
	updateEpoch string
	updateSeq   uint64
	generatedAt float64
	validUntil  float64
	retired     map[string]float64
	trace       weightTrace
}

func unixSeconds(now time.Time) float64    { return float64(now.UnixNano()) / 1e9 }
func finite(value float64) bool            { return !math.IsNaN(value) && !math.IsInf(value, 0) }
func rowKey(source, service string) string { return source + "|" + service }

func managedKey(service, address string) string { return service + "|" + address }

// -----------------------------------------------------------------------------
// Initialization
// -----------------------------------------------------------------------------

// initializeLocked makes a zero-value Halo usable; callers hold h.mu.
func (h *Halo) initializeLocked() {
	if h.rows != nil {
		return
	}
	h.rows = make(map[string]*weightedRow)
	h.managed = make(map[string]bool)
	h.retired = make(map[string]float64)
}

// -----------------------------------------------------------------------------
// Incoming policies and runtime validation
// -----------------------------------------------------------------------------

// Apply is the MQTT entry point; rejected updates leave the last valid rows intact.
func (h *Halo) Apply(update Update) {
	if update.Epoch == "" {
		return
	} // Empty rolling-upgrade messages contain no policy.
	err := h.Install(update)
	if err != nil {
		log.Printf("HALO rejected policy: %v", err)
	}
	h.trace.record(traceDir, update, err)
}

// Install checks a complete snapshot before replacing active rows or WRR scores.
func (h *Halo) Install(update Update) error {
	now := unixSeconds(time.Now())
	if update.Schema != 1 || update.Epoch == "" || strings.HasPrefix(update.Epoch, "l3:") ||
		len(update.Epoch) > 128 || update.Sequence == 0 ||
		!finite(update.GeneratedAt) || !finite(update.ValidUntil) || update.GeneratedAt <= 0 ||
		update.GeneratedAt > now+1 || update.ValidUntil <= now || update.ValidUntil <= update.GeneratedAt ||
		update.ValidUntil-update.GeneratedAt > 15.1 || len(update.Rows) > 4096 {
		return errors.New("invalid, expired or unsupported policy envelope")
	}
	rows, managed := make(map[string]*weightedRow, len(update.Rows)), make(map[string]bool)
	for _, row := range update.Rows {
		if err := validateRow(&row); err != nil {
			return err
		}
		key := rowKey(row.SourceIP, row.ServiceIP)
		if rows[key] != nil {
			return errors.New("duplicate source/service row")
		}
		byNamespace := make(map[netip.Addr]int, len(row.Weights))
		for index, weight := range row.Weights {
			byNamespace[netip.MustParseAddr(weight.NamespaceIP)] = index
		}
		rows[key] = &weightedRow{row: row, scores: make([]float64, len(row.Weights)), byNamespace: byNamespace}
		managed[managedKey(row.Service, row.ServiceIP)] = true
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	h.initializeLocked()
	for epoch, expiry := range h.retired {
		if expiry <= now {
			delete(h.retired, epoch)
		}
	}
	if h.retired[update.Epoch] > now || (h.updateEpoch == update.Epoch && update.Sequence <= h.updateSeq) || update.GeneratedAt < h.generatedAt {
		return errors.New("duplicate or older policy")
	}
	if h.updateEpoch != "" && h.updateEpoch != update.Epoch {
		if len(h.retired) >= 128 {
			return errors.New("too many manager restarts; inspect producer")
		}
		h.retired[h.updateEpoch] = h.validUntil
	}
	for service := range managed {
		h.managed[service] = true
	}
	// A periodic lease refresh must not restart WRR. Otherwise low-rate traffic
	// can repeatedly miss a small positive weight. Changed rows start new scores.
	for key, next := range rows {
		previous := h.rows[key]
		if previous != nil && previous.row.Service == next.row.Service &&
			previous.row.Status == next.row.Status && slices.Equal(previous.row.Weights, next.row.Weights) {
			next.scores = previous.scores
		}
	}
	h.rows = rows
	h.updateEpoch, h.updateSeq = update.Epoch, update.Sequence
	h.generatedAt, h.validUntil = update.GeneratedAt, update.ValidUntil
	return nil
}

// validateRow copies and sorts destinations before the shared policy is changed.
func validateRow(row *WeightRow) error {
	source, err := netip.ParseAddr(row.SourceIP)
	if err != nil {
		return errors.New("invalid source address")
	}
	service, err := netip.ParseAddr(row.ServiceIP)
	if err != nil || row.Service == "" || len(row.Weights) > 4096 {
		return errors.New("invalid service or weight collection")
	}
	row.SourceIP, row.ServiceIP = source.Unmap().String(), service.Unmap().String()
	if row.Status == "unavailable" {
		if len(row.Weights) != 0 {
			return errors.New("unavailable row cannot carry weights")
		}
		return nil
	}
	if row.Status != "local" && row.Status != "local_fallback" && row.Status != "capacity" && row.Status != "overload" {
		return errors.New("unsupported policy status")
	}
	row.Weights = append([]Weight(nil), row.Weights...)
	total := 0.0
	ids, addresses := make(map[string]bool), make(map[string]bool)
	for index := range row.Weights {
		item := &row.Weights[index]
		namespace, nsErr := netip.ParseAddr(item.NamespaceIP)
		instance, ipErr := netip.ParseAddr(item.InstanceIP)
		if nsErr != nil || ipErr != nil || item.ID == "" || ids[item.ID] || !finite(item.Weight) || item.Weight <= 0 || item.Weight > 1 {
			return errors.New("invalid or repeated weighted destination")
		}
		item.NamespaceIP, item.InstanceIP = namespace.Unmap().String(), instance.Unmap().String()
		if addresses[item.NamespaceIP] {
			return errors.New("destinations reuse a namespace address")
		}
		ids[item.ID], addresses[item.NamespaceIP] = true, true
		total += item.Weight
	}
	if math.Abs(total-1) > 1e-8 {
		return errors.New("partial weight row is not normalized")
	}
	sort.Slice(row.Weights, func(i, j int) bool { return row.Weights[i].ID < row.Weights[j].ID })
	return nil
}

// -----------------------------------------------------------------------------
// Source-specific smooth weighted round robin
// -----------------------------------------------------------------------------

// Pick keeps Algorithm compatibility; managed caller rows use PickForSource.
func (h *Halo) Pick(serviceIP netip.Addr, candidates []TableEntryCache.TableEntry) int {
	return h.PickForSource(netip.Addr{}, serviceIP, candidates)
}

// PickForSource requires every positive destination to match a resolved route.
// A deleted destination invalidates a row rather than changing its proportions.
func (h *Halo) PickForSource(sourceIP, serviceIP netip.Addr, candidates []TableEntryCache.TableEntry) int {
	if len(candidates) == 0 {
		return -1
	}
	for _, sip := range candidates[0].ServiceIP {
		address, _ := TableEntryCache.AddrFromIP(sip.Address)
		if address == serviceIP.Unmap() && sip.IpType == TableEntryCache.InstanceNumber {
			return 0
		}
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	h.initializeLocked()
	if !h.managed[managedKey(candidates[0].JobName, serviceIP.Unmap().String())] {
		// Preserve the original unmanaged choice without depending on another
		// algorithm class. Changing Random must not change HALO's implementation.
		return rand.IntN(len(candidates))
	}
	weighted := h.rows[rowKey(sourceIP.Unmap().String(), serviceIP.Unmap().String())]
	if weighted == nil || weighted.row.Status == "unavailable" || h.validUntil <= unixSeconds(time.Now()) {
		return -1
	}
	indices := make([]int, len(weighted.row.Weights))
	// Every positive weight must resolve to exactly one current route. Do not
	// redistribute a missing destination's share. Zero marks an unresolved route.
	for index := range candidates {
		candidate := &candidates[index]
		namespace, _ := TableEntryCache.AddrFromIP(candidate.Nsip)
		weightIndex, expected := weighted.byNamespace[namespace]
		if !expected || candidate.JobName != weighted.row.Service {
			continue
		}
		weight := weighted.row.Weights[weightIndex]
		instance := TableEntryCache.InstanceAddrsOf(candidate).V4.String()
		identity := fmt.Sprintf("%s/%d/%s", candidate.JobName, candidate.Instancenumber, instance)
		if instance != weight.InstanceIP || identity != weight.ID {
			continue
		}
		if indices[weightIndex] != 0 {
			return -1
		}
		indices[weightIndex] = index + 1
	}
	for _, index := range indices {
		if index == 0 {
			return -1
		}
	}
	winner, total := -1, 0.0
	// Smooth WRR adds each share, chooses the largest score and subtracts one
	// complete row from that winner. Scores carry forward to the next new flow.
	for index, weight := range weighted.row.Weights {
		weighted.scores[index] += weight.Weight
		total += weight.Weight
		if winner < 0 || weighted.scores[index] > weighted.scores[winner] {
			winner = index
		}
	}
	if winner < 0 {
		return -1
	}
	weighted.scores[winner] -= total
	return indices[winner] - 1
}
