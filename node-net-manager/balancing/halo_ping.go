package balancing

import (
	"context"
	"errors"
	"fmt"
	"math"
	"net"
	"net/netip"
	"os"
	"sync"
	"sync/atomic"
	"time"

	"golang.org/x/net/icmp"
	"golang.org/x/net/ipv4"
	"golang.org/x/net/ipv6"
)

var pingSequence atomic.Uint32

// probeTargets bounds probes to one batch and eight workers. Reporting and
// packet forwarding continue while probes time out or ICMP is blocked.
func (h *Halo) probeTargets(ctx context.Context, interval time.Duration) {
	if !h.probing.CompareAndSwap(false, true) {
		return
	}
	h.mu.Lock()
	targets := append([]ProbeTarget(nil), h.probes...)
	probe := h.probe
	h.mu.Unlock()
	if probe == nil {
		probe = pingHost
	}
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
						rtt, err := callProbe(ctx, probe, target.HostIP)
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

func callProbe(ctx context.Context, probe func(context.Context, string) (time.Duration, error),
	host string) (rtt time.Duration, err error) {
	defer func() {
		if value := recover(); value != nil {
			err = fmt.Errorf("HALO probe callback panicked: %v", value)
		}
	}()
	return probe(ctx, host)
}

// pingHost measures ICMP RTT only. A failed probe is not a zero RTT and is not
// counted as an application request failure. Existing root privileges suffice.
func pingHost(ctx context.Context, host string) (time.Duration, error) {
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
	sequence := int(pingSequence.Add(1) & 0xffff)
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
