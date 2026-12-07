package balancing

import (
	"context"
	"errors"
	"sync/atomic"
	"testing"
	"time"
)

func TestHaloPeriodicReportsStopWithContext(t *testing.T) {
	h := &Halo{Interval: 10 * time.Millisecond}
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	reports := make(chan Report, 10)
	ended := make(chan error, 1)
	go func() { ended <- h.Run(ctx, func(report Report) { reports <- report }) }()
	for i := 0; i < 3; i++ {
		select {
		case <-reports:
		case <-time.After(time.Second):
			t.Fatal("initial and periodic reports did not arrive")
		}
	}
	cancel()
	select {
	case err := <-ended:
		if !errors.Is(err, context.Canceled) {
			t.Fatalf("unexpected loop result: %v", err)
		}
	case <-time.After(time.Second):
		t.Fatal("report loop did not stop")
	}
}

func TestHaloDoesNotQueueOverlappingSends(t *testing.T) {
	h := &Halo{}
	started, release, finished := make(chan struct{}), make(chan struct{}), make(chan struct{})
	var calls atomic.Int32
	h.SendToCluster(func(Report) {
		calls.Add(1)
		close(started)
		<-release
		close(finished)
	})
	defer close(release)
	select {
	case <-started:
	case <-time.After(time.Second):
		t.Fatal("sender did not start")
	}
	for i := 0; i < 100; i++ {
		h.SendToCluster(func(Report) { calls.Add(1) })
	}
	if calls.Load() != 1 {
		t.Fatal("overlapping sends were started")
	}
	select {
	case <-finished:
		t.Fatal("sender unexpectedly finished before release")
	default:
	}
}

func TestHaloRejectsInvalidLoopConfiguration(t *testing.T) {
	if err := (&Halo{Interval: -time.Second}).Run(context.Background(), func(Report) {}); err == nil {
		t.Fatal("negative interval was accepted")
	}
	if err := (&Halo{}).Run(context.Background(), nil); err == nil {
		t.Fatal("missing sender was accepted")
	}
}
