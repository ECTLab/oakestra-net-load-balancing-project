package balancing

import (
	"NetManager/TableEntryCache"
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"fmt"
	"log"
	"math"
	"net"
	"net/netip"
	"os"
	"sort"
	"sync"
	"sync/atomic"
	"time"

	"golang.org/x/net/icmp"
	"golang.org/x/net/ipv4"
	"golang.org/x/net/ipv6"
)

// -----------------------------------------------------------------------------
// Policy state and configuration
// -----------------------------------------------------------------------------

type weightedRow struct {
	row    WeightRow
	scores []float64
}

// Halo owns policy installation, smooth WRR and independent host probes.
// The L3 datapath selects a destination per new flow. Established connections
// retain their destination; opaque HTTP/2 requests cannot be split here.
type Halo struct {
	Random
	Interval     time.Duration // Zero selects five-second reports.
	PingInterval time.Duration // Zero selects thirty-second probes.
	mu           sync.Mutex
	rows         map[string]*weightedRow
	managed      map[string]bool
	probes       []ProbeTarget
	pings        map[string]PathPing
	probeWake    chan struct{}
	epoch        string
	sequence     uint64
	lastReport   float64
	updateEpoch  string
	updateSeq    uint64
	generatedAt  float64
	validUntil   float64
	retired      map[string]float64
	sending      atomic.Bool
	running      atomic.Bool
	probing      atomic.Bool
	pingSequence atomic.Uint32
}

func unixSeconds(now time.Time) float64    { return float64(now.UnixNano()) / 1e9 }
func finite(value float64) bool            { return !math.IsNaN(value) && !math.IsInf(value, 0) }
func rowKey(source, service string) string { return source + "|" + service }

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
	h.pings = make(map[string]PathPing)
	h.retired = make(map[string]float64)
	h.probeWake = make(chan struct{}, 1)
	var epoch [16]byte
	if _, err := rand.Read(epoch[:]); err != nil {
		panic(fmt.Errorf("HALO epoch: %w", err))
	}
	h.epoch = hex.EncodeToString(epoch[:])
	h.lastReport = unixSeconds(time.Now().Add(-5 * time.Second))
}

// -----------------------------------------------------------------------------
// Independent report and ping schedules
// -----------------------------------------------------------------------------

// Run owns both schedules and rejects a second loop on the same object.
func (h *Halo) Run(ctx context.Context, send func(Report)) error {
	interval, pingInterval := h.Interval, h.PingInterval
	if interval == 0 {
		interval = 5 * time.Second
	}
	if pingInterval == 0 {
		pingInterval = 30 * time.Second
	}
	if interval < 0 || pingInterval < 0 || send == nil {
		return errors.New("HALO requires positive intervals and a sender")
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	if !h.running.CompareAndSwap(false, true) {
		return errors.New("HALO loop already running")
	}
	defer h.running.Store(false)
	h.mu.Lock()
	h.initializeLocked()
	wake := h.probeWake
	h.mu.Unlock()
	reports, pings := time.NewTicker(interval), time.NewTicker(pingInterval)
	defer reports.Stop()
	defer pings.Stop()
	h.SendToCluster(send)
	for {
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-reports.C:
			h.SendToCluster(send)
		case <-pings.C:
			h.probeTargets(ctx, pingInterval)
		case <-wake:
			h.probeTargets(ctx, pingInterval)
		}
	}
}

// -----------------------------------------------------------------------------
// Reports to the cluster manager
// -----------------------------------------------------------------------------

func (h *Halo) Report() Report {
	h.mu.Lock()
	defer h.mu.Unlock()
	h.initializeLocked()
	now := unixSeconds(time.Now())
	h.sequence++
	result := Report{Schema: 1, Kind: "paths", Epoch: h.epoch, Sequence: h.sequence,
		Start: h.lastReport, End: now, Paths: make([]PathPing, 0, len(h.pings))}
	h.lastReport = now
	for host, ping := range h.pings {
		if ping.ValidUntil > now {
			result.Paths = append(result.Paths, ping)
		} else {
			delete(h.pings, host)
		}
	}
	sort.Slice(result.Paths, func(i, j int) bool { return result.Paths[i].HostIP < result.Paths[j].HostIP })
	return result
}

// SendToCluster bounds slow or panicking callbacks to one in-flight goroutine.
func (h *Halo) SendToCluster(send func(Report)) {
	if send != nil && h.sending.CompareAndSwap(false, true) {
		go func() {
			defer h.sending.Store(false)
			defer func() {
				if value := recover(); value != nil {
					log.Printf("HALO report callback panicked: %v", value)
				}
			}()
			send(h.Report())
		}()
	}
}

// -----------------------------------------------------------------------------
// Incoming policies and runtime validation
// -----------------------------------------------------------------------------

func (h *Halo) Apply(update Update) {
	if update.Epoch == "" {
		return
	} // Empty rolling-upgrade messages contain no policy.
	if err := h.Install(update); err != nil {
		log.Printf("HALO rejected policy: %v", err)
	}
}

// Install checks a complete snapshot before replacing active rows or WRR scores.
func (h *Halo) Install(update Update) error {
	now := unixSeconds(time.Now())
	if update.Schema != 1 || update.Epoch == "" || len(update.Epoch) > 128 || update.Sequence == 0 ||
		!finite(update.GeneratedAt) || !finite(update.ValidUntil) || update.GeneratedAt <= 0 ||
		update.GeneratedAt > now+1 || update.ValidUntil <= now || update.ValidUntil <= update.GeneratedAt ||
		update.ValidUntil-update.GeneratedAt > 15.1 || len(update.Rows) > 4096 || len(update.Probes) > 4096 {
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
		rows[key] = &weightedRow{row: row, scores: make([]float64, len(row.Weights))}
		managed[row.ServiceIP] = true
	}
	probes, seen := make([]ProbeTarget, 0, len(update.Probes)), make(map[string]bool)
	for _, target := range update.Probes {
		address, err := netip.ParseAddr(target.HostIP)
		if err != nil || address.IsUnspecified() || address.IsMulticast() {
			return errors.New("invalid probe target")
		}
		target.HostIP = address.Unmap().String()
		if !seen[target.HostIP] {
			probes = append(probes, target)
			seen[target.HostIP] = true
		}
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
	h.rows, h.probes = rows, probes
	h.updateEpoch, h.updateSeq = update.Epoch, update.Sequence
	h.generatedAt, h.validUntil = update.GeneratedAt, update.ValidUntil
	select {
	case h.probeWake <- struct{}{}:
	default:
	}
	return nil
}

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
	if !h.managed[serviceIP.Unmap().String()] {
		return h.Random.Pick(serviceIP, candidates)
	}
	weighted := h.rows[rowKey(sourceIP.Unmap().String(), serviceIP.Unmap().String())]
	if weighted == nil || weighted.row.Status == "unavailable" || h.validUntil <= unixSeconds(time.Now()) {
		return -1
	}
	indices := make([]int, len(weighted.row.Weights))
	for w, weight := range weighted.row.Weights {
		indices[w] = -1
		for index := range candidates {
			candidate := &candidates[index]
			namespace, _ := TableEntryCache.AddrFromIP(candidate.Nsip)
			instance := TableEntryCache.InstanceAddrsOf(candidate).V4
			identity := fmt.Sprintf("%s/%d/%s", candidate.JobName, candidate.Instancenumber, instance)
			if candidate.JobName == weighted.row.Service && namespace.String() == weight.NamespaceIP && instance.String() == weight.InstanceIP && identity == weight.ID {
				if indices[w] != -1 {
					return -1
				}
				indices[w] = index
			}
		}
		if indices[w] < 0 {
			return -1
		}
	}
	winner, total := -1, 0.0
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
	return indices[winner]
}

// -----------------------------------------------------------------------------
// Destination host pings
// -----------------------------------------------------------------------------

// probeTargets bounds probes to one batch and eight workers. Reporting and
// packet forwarding continue while probes time out or ICMP is blocked.
func (h *Halo) probeTargets(ctx context.Context, interval time.Duration) {
	if !h.probing.CompareAndSwap(false, true) {
		return
	}
	h.mu.Lock()
	targets := append([]ProbeTarget(nil), h.probes...)
	h.mu.Unlock()
	go func() {
		defer h.probing.Store(false)
		jobs := make(chan ProbeTarget)
		var workers sync.WaitGroup
		for worker := 0; worker < 8; worker++ {
			workers.Add(1)
			go func() {
				defer workers.Done()
				for target := range jobs {
					h.mu.Lock()
					previous := h.pings[target.HostIP]
					h.mu.Unlock()
					if previous.MeasuredAt+interval.Seconds() > unixSeconds(time.Now()) {
						continue
					}
					total, samples := 0.0, 0
					for attempt := 0; attempt < 3 && ctx.Err() == nil; attempt++ {
						rtt, err := h.pingHost(ctx, target.HostIP)
						if err == nil && rtt >= 0 && !math.IsInf(rtt.Seconds(), 0) {
							total += rtt.Seconds()
							samples++
						}
					}
					if samples > 0 {
						measuredAt := unixSeconds(time.Now())
						h.mu.Lock()
						h.pings[target.HostIP] = PathPing{HostIP: target.HostIP, RTTSeconds: total / float64(samples),
							Samples: samples, MeasuredAt: measuredAt, ValidUntil: measuredAt + 3*interval.Seconds()}
						h.mu.Unlock()
					}
				}
			}()
		}
		for _, target := range targets {
			select {
			case jobs <- target:
			case <-ctx.Done():
				close(jobs)
				workers.Wait()
				return
			}
		}
		close(jobs)
		workers.Wait()
	}()
}

// pingHost measures ICMP RTT only. A failed probe is not a zero RTT and is not
// counted as an application request failure. Existing root privileges suffice.
func (h *Halo) pingHost(ctx context.Context, host string) (rtt time.Duration, err error) {
	defer func() {
		if value := recover(); value != nil {
			err = fmt.Errorf("HALO ping panicked: %v", value)
		}
	}()
	address, err := netip.ParseAddr(host)
	if err != nil {
		return 0, err
	}
	network, listen, protocol := "ip4:icmp", "0.0.0.0", 1
	var requestType icmp.Type = ipv4.ICMPTypeEcho
	var replyType icmp.Type = ipv4.ICMPTypeEchoReply
	if address.Is6() {
		network, listen, protocol = "ip6:ipv6-icmp", "::", 58
		requestType, replyType = ipv6.ICMPTypeEchoRequest, ipv6.ICMPTypeEchoReply
	}
	connection, err := icmp.ListenPacket(network, listen)
	if err != nil {
		return 0, err
	}
	defer connection.Close()
	deadline := time.Now().Add(time.Second)
	if limit, ok := ctx.Deadline(); ok && limit.Before(deadline) {
		deadline = limit
	}
	if err = connection.SetDeadline(deadline); err != nil {
		return 0, err
	}
	sequence := int(h.pingSequence.Add(1) & 0xffff)
	echo := &icmp.Echo{ID: os.Getpid() & 0xffff, Seq: sequence, Data: []byte("oak-halo")}
	payload, err := (&icmp.Message{Type: requestType, Body: echo}).Marshal(nil)
	if err != nil {
		return 0, err
	}
	started := time.Now()
	if _, err = connection.WriteTo(payload, &net.IPAddr{IP: net.ParseIP(host)}); err != nil {
		return 0, err
	}
	buffer := make([]byte, 1500)
	for ctx.Err() == nil {
		count, peer, readErr := connection.ReadFrom(buffer)
		if readErr != nil {
			return 0, readErr
		}
		message, parseErr := icmp.ParseMessage(protocol, buffer[:count])
		if parseErr != nil || message.Type != replyType {
			continue
		}
		reply, ok := message.Body.(*icmp.Echo)
		peerAddress, parsePeerErr := netip.ParseAddr(peer.String())
		if ok && parsePeerErr == nil && peerAddress.Unmap() == address.Unmap() && reply.ID == echo.ID && reply.Seq == echo.Seq {
			return time.Since(started), nil
		}
	}
	return 0, errors.New("ping cancelled")
}
