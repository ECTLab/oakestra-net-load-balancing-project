package balancing

import (
	"NetManager/TableEntryCache"
	"context"
	"fmt"
	"math"
	"net"
	"net/netip"
	"sync"
	"testing"
	"time"
)

func policyFixture() (Update, []TableEntryCache.TableEntry) {
	now := unixSeconds(time.Now())
	candidates := make([]TableEntryCache.TableEntry, 2)
	weights := make([]Weight, 2)
	for index := range candidates {
		namespace := fmt.Sprintf("10.1.0.%d", index+1)
		instance := fmt.Sprintf("10.2.0.%d", index+1)
		candidates[index] = TableEntryCache.TableEntry{JobName: "app.ns.web.ns", Instancenumber: index + 1,
			Nsip: net.ParseIP(namespace), ServiceIP: []TableEntryCache.ServiceIP{
				{IpType: TableEntryCache.InstanceNumber, Address: net.ParseIP(instance)},
				{IpType: TableEntryCache.RoundRobin, Address: net.ParseIP("10.30.0.1")}}}
		weights[index] = Weight{ID: fmt.Sprintf("app.ns.web.ns/%d/%s", index+1, instance),
			NamespaceIP: namespace, InstanceIP: instance, Weight: []float64{.8, .2}[index]}
	}
	return Update{Schema: 1, Epoch: "manager-1", Sequence: 1, GeneratedAt: now, ValidUntil: now + 10,
		Rows: []WeightRow{{Service: "app.ns.web.ns", ServiceIP: "10.30.0.1", SourceIP: "10.1.1.1",
			Status: "local", Weights: weights}}}, candidates
}

func TestHaloSourceSpecificSmoothWRR(t *testing.T) {
	policy, candidates := policyFixture()
	second := policy.Rows[0]
	second.SourceIP = "10.1.1.2"
	second.Weights = append([]Weight(nil), second.Weights...)
	second.Weights[0].Weight, second.Weights[1].Weight = .1, .9
	policy.Rows = append(policy.Rows, second)
	h := &Halo{}
	if err := h.Install(policy); err != nil {
		t.Fatal(err)
	}
	for source, expected := range map[string]int{"10.1.1.1": 800, "10.1.1.2": 100} {
		counts := [2]int{}
		for attempt := 0; attempt < 1000; attempt++ {
			index := h.PickForSource(netip.MustParseAddr(source), netip.MustParseAddr("10.30.0.1"), candidates)
			if index < 0 || index > 1 {
				t.Fatal("no selection", index)
			}
			counts[index]++
		}
		if counts[0] != expected {
			t.Fatalf("source %s: %v", source, counts)
		}
	}
}

func TestHaloMissingOrExpiredRowNeverRenormalizesOrFallsBack(t *testing.T) {
	policy, candidates := policyFixture()
	h := &Halo{}
	if err := h.Install(policy); err != nil {
		t.Fatal(err)
	}
	source, target := netip.MustParseAddr("10.1.1.1"), netip.MustParseAddr("10.30.0.1")
	if h.PickForSource(source, target, candidates[:1]) != -1 {
		t.Fatal("missing positive destination was ignored")
	}
	if h.PickForSource(netip.MustParseAddr("10.1.1.3"), target, candidates) != -1 {
		t.Fatal("missing source row used Random")
	}
	h.mu.Lock()
	h.validUntil = unixSeconds(time.Now()) - 1
	h.mu.Unlock()
	if h.PickForSource(source, target, candidates) != -1 {
		t.Fatal("expired policy remained active")
	}
}

func TestHaloInvalidPolicyIsAtomicAndDuplicatePreservesScores(t *testing.T) {
	for _, mutate := range []func(*Update){
		func(u *Update) { u.Rows[0].Weights[0].Weight = math.NaN() },
		func(u *Update) { u.Rows[0].Weights = u.Rows[0].Weights[:1] },
		func(u *Update) { u.Rows[0].Status = "unknown" },
		func(u *Update) { u.ValidUntil = u.GeneratedAt - 1 },
		func(u *Update) { u.Rows = append(u.Rows, u.Rows[0]) },
	} {
		policy, candidates := policyFixture()
		h := &Halo{}
		if err := h.Install(policy); err != nil {
			t.Fatal(err)
		}
		h.PickForSource(netip.MustParseAddr("10.1.1.1"), netip.MustParseAddr("10.30.0.1"), candidates)
		before := h.rows["10.1.1.1|10.30.0.1"]
		invalid, _ := policyFixture()
		invalid.Sequence = 2
		mutate(&invalid)
		if err := h.Install(invalid); err == nil {
			t.Fatal("invalid policy accepted")
		}
		if h.rows["10.1.1.1|10.30.0.1"] != before {
			t.Fatal("rejection changed the active snapshot")
		}
		if err := h.Install(policy); err == nil {
			t.Fatal("duplicate accepted")
		}
		if h.rows["10.1.1.1|10.30.0.1"] != before {
			t.Fatal("duplicate reset scores")
		}
	}
}

func TestHaloRetiredManagerCannotReappear(t *testing.T) {
	policy, _ := policyFixture()
	h := &Halo{}
	if err := h.Install(policy); err != nil {
		t.Fatal(err)
	}
	policy.Epoch = "manager-2"
	if err := h.Install(policy); err != nil {
		t.Fatal(err)
	}
	policy.Epoch = "manager-1"
	policy.Sequence = 99
	if err := h.Install(policy); err == nil {
		t.Fatal("retired manager replay accepted")
	}
}

func TestHaloConcurrentInstallReportAndSelection(t *testing.T) {
	policy, candidates := policyFixture()
	h := &Halo{}
	if err := h.Install(policy); err != nil {
		t.Fatal(err)
	}
	var workers sync.WaitGroup
	for worker := 0; worker < 32; worker++ {
		workers.Add(1)
		go func() {
			defer workers.Done()
			for i := 0; i < 1000; i++ {
				if h.PickForSource(netip.MustParseAddr("10.1.1.1"), netip.MustParseAddr("10.30.0.1"), candidates) < 0 {
					t.Error("valid selection failed")
					return
				}
				if i%100 == 0 {
					h.Report()
				}
			}
		}()
	}
	for sequence := uint64(2); sequence <= 100; sequence++ {
		policy.Sequence = sequence
		if err := h.Install(policy); err != nil {
			t.Fatal(err)
		}
	}
	workers.Wait()
}

func TestHaloCallbackPanicDoesNotDisableNextReport(t *testing.T) {
	h := &Halo{}
	h.SendToCluster(func(Report) { panic("deliberately faulty test callback") })
	deadline := time.Now().Add(time.Second)
	for h.sending.Load() && time.Now().Before(deadline) {
		time.Sleep(time.Millisecond)
	}
	received := make(chan struct{}, 1)
	h.SendToCluster(func(Report) { received <- struct{}{} })
	select {
	case <-received:
	case <-time.After(time.Second):
		t.Fatal("callback panic disabled reporting")
	}
}

func TestHaloIndependentProbeSchedule(t *testing.T) {
	h := &Halo{Interval: 5 * time.Millisecond, PingInterval: 20 * time.Millisecond,
		probe: func(context.Context, string) (time.Duration, error) { return time.Millisecond, nil }}
	policy, _ := policyFixture()
	policy.Probes = []ProbeTarget{{HostIP: "127.0.0.1"}}
	if err := h.Install(policy); err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	ended := make(chan error, 1)
	reports := make(chan Report, 50)
	go func() { ended <- h.Run(ctx, func(report Report) { reports <- report }) }()
	defer func() { cancel(); <-ended }()
	deadline := time.After(time.Second)
	for {
		select {
		case report := <-reports:
			if len(report.Paths) > 0 && report.Paths[0].Samples == 3 {
				return
			}
		case <-deadline:
			t.Fatal("independent ping samples did not reach reports")
		}
	}
}

func TestHaloLongProbeIntervalUsesItsOwnLease(t *testing.T) {
	h := &Halo{}
	h.mu.Lock()
	h.initializeLocked()
	now := unixSeconds(time.Now())
	h.pings["127.0.0.1"] = PathPing{HostIP: "127.0.0.1", RTTSeconds: .001, Samples: 3,
		MeasuredAt: now - 120, ValidUntil: now + 300}
	h.pings["127.0.0.2"] = PathPing{HostIP: "127.0.0.2", RTTSeconds: .001, Samples: 3,
		MeasuredAt: now - 120, ValidUntil: now - 1}
	h.mu.Unlock()
	report := h.Report()
	if len(report.Paths) != 1 || report.Paths[0].HostIP != "127.0.0.1" {
		t.Fatal("independent ping lease was not honored", report)
	}
	if len(h.pings) != 1 {
		t.Fatal("expired probe entries were not removed")
	}
}
