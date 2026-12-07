package balancing

import (
	"context"
	"errors"
	"sync/atomic"
	"time"
)

// Halo holds the worker hooks and reuses Random for destination selection.
type Halo struct {
	Random
	Interval time.Duration // Zero selects the five-second default.
	sending  atomic.Bool
}

// Run owns the report timer. Call it once after NodeEngine registration.
func (h *Halo) Run(ctx context.Context, send func(Report)) error {
	interval := h.Interval
	if interval == 0 {
		interval = 5 * time.Second
	}
	if interval < 0 || send == nil {
		return errors.New("balancing requires a positive interval and a report sender")
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	ticker := time.NewTicker(interval)
	defer ticker.Stop()
	h.SendToCluster(send)
	for {
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-ticker.C:
			h.SendToCluster(send)
		}
	}
}

func (*Halo) Report() Report { return Report{} }
func (*Halo) Apply(Update)   {}

// SendToCluster queues at most one send; a slow peer cannot build up goroutines.
func (h *Halo) SendToCluster(send func(Report)) {
	if send != nil && h.sending.CompareAndSwap(false, true) {
		go func() {
			defer h.sending.Store(false)
			send(h.Report())
		}()
	}
}
