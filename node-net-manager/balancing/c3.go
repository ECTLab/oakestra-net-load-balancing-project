// C3, edge level: a comparison algorithm, not active by default.
//
// Where it runs: in the calling service of the comparison tests, which reports the
// result of each request. NetManager cannot use it without that report.
// Used for: sending a request to the instance with the best score from response
// time and queue size, and limiting the request rate to each instance.

package balancing

// References: C3, NSDI 2015, Sections 3-4 and Algorithms 1/2; authors' absim
// commit 348dac6afbc06532dda2d9da31808cfec5746d63, simulations/client.py.
// https://www.usenix.org/conference/nsdi15/technical-sessions/presentation/suresh
// https://github.com/lalithsuresh/absim/tree/348dac6afbc06532dda2d9da31808cfec5746d63

import (
	"NetManager/TableEntryCache"
	"context"
	"errors"
	"math"
	"net/netip"
	"sort"
	"sync"
	"time"
)

// C3Config describes one real C3 coordinator, not a count of TCP connections.
// Clients is the number of competing coordinators in the paper's queue estimate.
// Rates are requests per Interval; CubicC uses milliseconds, as in absim.
type C3Config struct {
	Clients    int
	Interval   time.Duration
	Beta       float64
	CubicC     float64
	MaxStep    float64
	Hysteresis time.Duration
}

// C3 implements replica ranking AND rate control/backpressure from NSDI'15,
// Algorithms 1 and 2. Server service time and queue-after-completion feedback
// are required. TCP flow duration is not an RPC response-time measurement.
//
// Acquire/Complete are the native request API. The unchanged packet selector
// additionally needs OnDispatch to associate its selected flow with a real RPC
// completion. Without that adapter Pick fails closed; it cannot invent feedback.
type C3 struct {
	OnDispatch func(*C3Request) error // Set once before concurrent use.
	config     C3Config
	mu         sync.Mutex
	groups     map[string]*c3Group
}

// C3Request is an exactly-once completion handle, owned by the selected class.
// Index refers to the candidate slice passed to Acquire, never to a new table.
type C3Request struct {
	Index     int
	SourceIP  netip.Addr
	ServiceIP netip.Addr
	Replica   TableEntryCache.TableEntry
	owner     *C3
	group     *c3Group
	backend   *c3Backend
	completed *bool // Shared by handle copies; protected by group.mu.
}

// C3Feedback is piggybacked by the application server in the original design.
// RoundTrip excludes local admission/backpressure wait, and includes the RPC.
type C3Feedback struct {
	RoundTrip   time.Duration
	ServiceTime time.Duration
	QueueAfter  uint64
}

type c3Group struct {
	mu       sync.Mutex
	gate     chan struct{} // One waiting admission loop per replica group.
	created  time.Time
	backends map[string]*c3Backend
}

type c3Backend struct {
	pending                                    uint64  // This coordinator's admitted, unfinished RPCs.
	observed                                   bool    // Whether real server feedback initialized the estimates.
	network, service, queue                    float64 // Milliseconds, milliseconds, waiting requests.
	rate, tokens, refilled                     float64 // RPCs/interval, available tokens, last refill in ms.
	receive, count, windowStart                float64 // Replies/interval, this bucket's replies, bucket start in ms.
	lastDecrease, lastIncrease, rateAtDecrease float64 // CUBIC event times in ms and rate at the last decrease.
}

var _ Controller = (*C3)(nil)
var _ SourceAlgorithm = (*C3)(nil)

// NewC3 uses paper defaults for delta=20 ms, beta=.2, smax=10 and hysteresis
// of two intervals. CubicC=4e-6 is the authors' simulator setting, not a measured
// server parameter. Zero optional fields select these documented defaults.
func NewC3(config C3Config) (*C3, error) {
	if config.Clients <= 0 {
		return nil, errors.New("C3 requires the actual number of competing coordinators")
	}
	if config.Interval == 0 {
		config.Interval = 20 * time.Millisecond
	}
	if config.Beta == 0 {
		config.Beta = .2
	}
	if config.CubicC == 0 {
		config.CubicC = .000004
	}
	if config.MaxStep == 0 {
		config.MaxStep = 10
	}
	if config.Hysteresis == 0 {
		config.Hysteresis = 2 * config.Interval
	}
	if config.Interval <= 0 || config.Hysteresis < 0 || config.Beta <= 0 || config.Beta >= 1 ||
		!c3Positive(config.CubicC) || !c3Positive(config.MaxStep) || math.IsNaN(config.Beta) {
		return nil, errors.New("invalid C3 rate-control configuration")
	}
	return &C3{config: config, groups: make(map[string]*c3Group)}, nil
}

// c3Positive accepts only finite positive rate-control parameters.
func c3Positive(value float64) bool { return value > 0 && !math.IsInf(value, 0) && !math.IsNaN(value) }

// Apply deliberately ignores HALO weights: C3 learns from its own RPC feedback.
func (*C3) Apply(Update) {}

// Pick is the source-agnostic compatibility entry point for PickForSource.
func (algorithm *C3) Pick(serviceIP netip.Addr, candidates []TableEntryCache.TableEntry) int {
	return algorithm.PickForSource(netip.Addr{}, serviceIP, candidates)
}

// PickForSource hands one admitted RPC handle to a real completion adapter.
// It is not a nonblocking packet-loop replacement; use cancellable Acquire for RPCs.
func (algorithm *C3) PickForSource(sourceIP, serviceIP netip.Addr, candidates []TableEntryCache.TableEntry) (chosen int) {
	chosen = -1
	if algorithm == nil || algorithm.OnDispatch == nil {
		return
	}
	request, err := algorithm.Acquire(context.Background(), sourceIP, serviceIP, candidates)
	if err != nil {
		return
	}
	// A bad adapter releases the reservation and cannot crash the packet loop.
	defer func() {
		if recover() != nil {
			_ = algorithm.Complete(request, nil)
			chosen = -1
		}
	}()
	if err = algorithm.OnDispatch(request); err != nil {
		_ = algorithm.Complete(request, nil)
		return
	}
	return request.Index
}

// Acquire waits for a real token. Cancellation returns without a reservation.
// A waiting group releases its data lock, so completion and other groups run.
// The caller must Complete every returned handle, including transport failures.
func (algorithm *C3) Acquire(ctx context.Context, sourceIP, serviceIP netip.Addr, candidates []TableEntryCache.TableEntry) (*C3Request, error) {
	if algorithm == nil || algorithm.config.Clients <= 0 || ctx == nil {
		return nil, errors.New("C3 is not configured")
	}
	replicas, key := orderedReplicas(serviceIP, candidates)
	if len(replicas) == 0 {
		return nil, errors.New("invalid C3 replica group")
	}
	key += "|" + sourceIP.Unmap().String()
	algorithm.mu.Lock()
	group := algorithm.groups[key]
	if group == nil {
		group = &c3Group{gate: make(chan struct{}, 1), created: time.Now(), backends: make(map[string]*c3Backend)}
		algorithm.groups[key] = group
	}
	algorithm.mu.Unlock()
	select {
	case group.gate <- struct{}{}:
		defer func() { <-group.gate }()
	case <-ctx.Done():
		return nil, ctx.Err()
	}
	for {
		if err := ctx.Err(); err != nil {
			return nil, err
		}
		group.mu.Lock()
		// Use the same locked clock order as completion when accruing tokens.
		millis := time.Since(group.created).Seconds() * 1000
		// Remove departed replicas once their outstanding requests have drained.
		live := make(map[string]bool, len(replicas))
		for _, replica := range replicas {
			live[replica.id] = true
			if group.backends[replica.id] == nil {
				group.backends[replica.id] = &c3Backend{rate: 5, receive: 10, rateAtDecrease: 10,
					refilled: millis, windowStart: millis}
			}
		}
		for id, backend := range group.backends {
			if !live[id] && backend.pending == 0 {
				delete(group.backends, id)
			}
		}
		ranked := append([]orderedReplica(nil), replicas...)
		sort.SliceStable(ranked, func(i, j int) bool {
			return algorithm.score(group.backends[ranked[i].id]) < algorithm.score(group.backends[ranked[j].id])
		})
		wait := math.Inf(1)
		for _, replica := range ranked {
			backend := group.backends[replica.id]
			algorithm.refill(backend, millis)
			if backend.tokens >= 1 {
				// Cancellation can happen while waiting for the group's lock.
				if err := ctx.Err(); err != nil {
					group.mu.Unlock()
					return nil, err
				}
				backend.tokens--
				backend.pending++
				group.mu.Unlock()
				return &C3Request{Index: replica.index, SourceIP: sourceIP, ServiceIP: serviceIP,
					Replica: candidates[replica.index], owner: algorithm, group: group, backend: backend, completed: new(bool)}, nil
			}
			wait = math.Min(wait, (1-backend.tokens)*algorithm.intervalMS()/backend.rate)
		}
		group.mu.Unlock()
		// Round up to a nanosecond; do not advance a fake clock or force a token.
		delay := time.Duration(math.Ceil(wait * float64(time.Millisecond)))
		if delay < time.Microsecond {
			delay = time.Microsecond
		}
		timer := time.NewTimer(delay)
		select {
		case <-ctx.Done():
			timer.Stop()
			return nil, ctx.Err()
		case <-timer.C:
		}
	}
}

// intervalMS converts the configured duration to the units used by the reference.
func (algorithm *C3) intervalMS() float64 { return algorithm.config.Interval.Seconds() * 1000 }

// score is C3's network + theta^3 * service-time ranking. It corresponds to
// absim Client.computeExpectedDelay; pending belongs to this coordinator.
func (algorithm *C3) score(backend *c3Backend) float64 {
	if !backend.observed {
		return 0
	} // Authors' cold-start exploration rule.
	theta := 1 + float64(backend.pending)*float64(algorithm.config.Clients) + backend.queue
	return backend.network + math.Pow(theta, 3)*backend.service
}

// refill accrues tokens at the existing rate, capped at absim's 50-token bucket.
func (algorithm *C3) refill(backend *c3Backend, nowMS float64) {
	backend.tokens = math.Min(50, backend.tokens+backend.rate*(nowMS-backend.refilled)/algorithm.intervalMS())
	backend.refilled = nowMS
}

// Completed full intervals, including empty intervals, update the reply rate.
// This avoids absim's comparison of a bucket index with a millisecond interval.
func (algorithm *C3) receiveRate(backend *c3Backend, nowMS float64) {
	interval := algorithm.intervalMS()
	slots := math.Floor((nowMS - backend.windowStart) / interval)
	if slots >= 1 {
		backend.receive = (.9*backend.count + .1*backend.receive) * math.Pow(.1, slots-1)
		backend.count = 0
		backend.windowStart += slots * interval
	}
}

// updateRate applies C3's CUBIC increase or multiplicative decrease, corresponding
// to absim Client.updateRates. Token refill happens before this rate change.
func (algorithm *C3) updateRate(backend *c3Backend, nowMS float64) {
	if backend.rate < backend.receive {
		elapsed := nowMS - backend.lastDecrease
		backend.lastIncrease = nowMS
		target := algorithm.config.CubicC*math.Pow(elapsed-math.Cbrt(backend.rateAtDecrease*algorithm.config.Beta/algorithm.config.CubicC), 3) + backend.rateAtDecrease
		backend.rate = math.Max(.0001, math.Min(backend.rate+algorithm.config.MaxStep, target))
	} else if backend.rate > backend.receive && nowMS-backend.lastIncrease > algorithm.config.Hysteresis.Seconds()*1000 {
		backend.rateAtDecrease = backend.rate
		backend.rate = math.Max(.0001, backend.rate*algorithm.config.Beta)
		backend.lastDecrease = nowMS
	}
}

// Complete releases pending work exactly once. Nil feedback means RPC failure:
// it releases the reservation without making up a server latency or queue size.
// Invalid feedback also releases the request, and returns a visible error.
func (algorithm *C3) Complete(request *C3Request, feedback *C3Feedback) error {
	if request == nil || request.owner != algorithm || algorithm == nil || request.completed == nil {
		return errors.New("foreign C3 request")
	}
	group := request.group
	group.mu.Lock()
	defer group.mu.Unlock()
	if *request.completed {
		return errors.New("C3 request already completed")
	}
	*request.completed = true
	backend := request.backend
	backend.pending--
	if feedback == nil {
		return nil
	}
	if feedback.ServiceTime <= 0 || feedback.RoundTrip < feedback.ServiceTime {
		return errors.New("C3 requires valid server service time and RPC round-trip time")
	}
	nowMS := time.Since(group.created).Seconds() * 1000
	service := feedback.ServiceTime.Seconds() * 1000
	network := (feedback.RoundTrip - feedback.ServiceTime).Seconds() * 1000
	queue := float64(feedback.QueueAfter)
	if !backend.observed {
		backend.network, backend.service, backend.queue = network, service, queue
		backend.observed = true
	} else {
		backend.network = .9*network + .1*backend.network
		backend.service = .9*service + .1*backend.service
		backend.queue = .9*queue + .1*backend.queue
	}
	algorithm.refill(backend, nowMS) // Accrue at the old rate before changing it.
	algorithm.receiveRate(backend, nowMS)
	backend.count++
	algorithm.updateRate(backend, nowMS)
	return nil
}

// Reset clears an idle source/service group's feedback. Active handles finish
// first; retaining its gate prevents a concurrent caller from creating a second
// admission queue for the same group.
func (algorithm *C3) Reset(sourceIP, serviceIP netip.Addr, service string) error {
	key := service + "|" + serviceIP.Unmap().String() + "|" + sourceIP.Unmap().String()
	algorithm.mu.Lock()
	defer algorithm.mu.Unlock()
	group := algorithm.groups[key]
	if group == nil {
		return nil
	}
	select {
	case group.gate <- struct{}{}:
		defer func() { <-group.gate }()
	default:
		return errors.New("C3 replica group is admitting requests")
	}
	group.mu.Lock()
	defer group.mu.Unlock()
	for _, backend := range group.backends {
		if backend.pending != 0 {
			return errors.New("C3 requests are still outstanding")
		}
	}
	group.backends = make(map[string]*c3Backend)
	group.created = time.Now()
	return nil
}
