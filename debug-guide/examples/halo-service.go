// A single-file, instrumented test application. Counters describe real HTTP
// events only; this program does not invent telemetry or calculate HALO weights.
// See debug-guide/README.md for building, calibration and cleanup.
package main

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/signal"
	"path/filepath"
	"sync"
	"sync/atomic"
	"syscall"
	"time"
)

type outcome struct {
	InstanceIP  string `json:"instance_ip"`
	NamespaceIP string `json:"namespace_ip,omitempty"`
	Succeeded   uint64 `json:"succeeded"`
	Failed      uint64 `json:"failed"`
}

type source struct {
	PathOutcomesSupported bool      `json:"path_outcomes_supported"`
	UnattributedCompleted uint64    `json:"unattributed_completed"`
	Service               string    `json:"service"`
	ServiceIP             string    `json:"service_ip"`
	SourceIP              string    `json:"source_ip"`
	AttemptsStarted       uint64    `json:"attempts_started"`
	Succeeded             uint64    `json:"succeeded"`
	Failed                uint64    `json:"failed"`
	Open                  uint64    `json:"open"`
	DurationSeconds       float64   `json:"duration_seconds"`
	PathCoverageComplete  bool      `json:"path_coverage_complete"`
	Outcomes              []outcome `json:"outcomes"`
}

type snapshot struct {
	Schema           int      `json:"schema"`
	Epoch            string   `json:"epoch"`
	ObservedAt       float64  `json:"observed_at"`
	Ready            bool     `json:"ready"`
	Processed        uint64   `json:"processed"`
	Arrivals         uint64   `json:"arrivals"`
	ServiceStarts    uint64   `json:"service_starts"`
	QueueWaitSeconds float64  `json:"queue_wait_seconds"`
	Sources          []source `json:"sources"`
}

type application struct {
	fileMu    sync.Mutex
	mu        sync.Mutex
	state     snapshot
	caller    source
	outcomes  map[string]outcome
	semaphore chan struct{}
	client    *http.Client
	target    string
	namespace string
	work      int
	failEvery uint64
}

var workResult atomic.Uint64

func main() {
	listen := flag.String("listen", ":8080", "existing application HTTP listener")
	observations := flag.String("observations", "/run/halo/observations.json", "atomic provider file")
	target := flag.String("target", "", "optional downstream HTTP URL; this process becomes an ingress gateway")
	service := flag.String("target-service", "", "full Oakestra job name of the downstream target")
	workers := flag.Int("workers", 2, "concurrent processing slots, with a measured admission queue")
	work := flag.Int("work", 2000000, "fixed integer operations per request")
	failEvery := flag.Uint64("fail-every", 0, "return HTTP 503 on every Nth processed request; zero disables")
	flag.Parse()
	if *workers < 1 || *work < 0 {
		log.Fatal("workers must be positive; work must be nonnegative")
	}
	var epoch [16]byte
	if _, err := rand.Read(epoch[:]); err != nil {
		log.Fatal(err)
	}
	app := &application{state: snapshot{Schema: 1, Epoch: hex.EncodeToString(epoch[:]), Sources: []source{}},
		outcomes: make(map[string]outcome), semaphore: make(chan struct{}, *workers), namespace: ownAddress(),
		work: *work, failEvery: *failEvery, target: *target,
		client: &http.Client{Timeout: 10 * time.Second, Transport: &http.Transport{DisableKeepAlives: true}}}
	if *target != "" {
		parsed, err := url.Parse(*target)
		if err != nil || parsed.Scheme != "http" || net.ParseIP(parsed.Hostname()) == nil || *service == "" {
			log.Fatal("target requires an HTTP service IP and target-service requires its full job name")
		}
		app.caller = source{Service: *service, ServiceIP: parsed.Hostname(), SourceIP: app.namespace, PathOutcomesSupported: true,
			PathCoverageComplete: true, Outcomes: []outcome{}}
	}
	listener, err := net.Listen("tcp", *listen)
	if err != nil {
		log.Fatal(err)
	}
	app.state.Ready = true
	ctx, cancel := signal.NotifyContext(context.Background(), syscall.SIGTERM, syscall.SIGINT)
	defer cancel()
	go app.publish(ctx, *observations)
	mux := http.NewServeMux()
	mux.HandleFunc("/", app.handle)
	server := &http.Server{Handler: mux, ReadHeaderTimeout: 5 * time.Second}
	go func() {
		if err := server.Serve(listener); err != http.ErrServerClosed {
			log.Printf("HTTP server stopped: %v", err)
			cancel()
		}
	}()
	log.Printf("HALO test service ready; source namespace=%s gateway=%t", app.namespace, *target != "")
	<-ctx.Done()
	app.mu.Lock()
	app.state.Ready = false
	app.mu.Unlock()
	app.writeSnapshot(*observations)
	shutdown, done := context.WithTimeout(context.Background(), 12*time.Second)
	defer done()
	if err := server.Shutdown(shutdown); err != nil {
		log.Printf("Shutdown: %v", err)
	}
}

func ownAddress() string {
	if value := os.Getenv("HALO_SOURCE_IP"); net.ParseIP(value) != nil {
		return value
	}
	addresses, err := net.InterfaceAddrs()
	if err != nil {
		log.Fatal(err)
	}
	for _, address := range addresses {
		if network, ok := address.(*net.IPNet); ok && !network.IP.IsLoopback() && network.IP.To4() != nil {
			return network.IP.String()
		}
	}
	log.Fatal("No source namespace IPv4 address was found")
	return ""
}

func (app *application) handle(writer http.ResponseWriter, request *http.Request) {
	queued := time.Now()
	app.mu.Lock()
	app.state.Arrivals++
	app.mu.Unlock()
	select {
	case app.semaphore <- struct{}{}:
		defer func() { <-app.semaphore }()
	case <-request.Context().Done():
		return
	} // A rejected/cancelled queue entry was not processed.
	app.mu.Lock()
	app.state.ServiceStarts++
	app.state.QueueWaitSeconds += time.Since(queued).Seconds()
	number := app.state.ServiceStarts
	app.mu.Unlock()
	value := uint64(1)
	for step := 0; step < app.work; step++ {
		value = value*6364136223846793005 + uint64(step) + 1
	}
	workResult.Store(value)
	status, body := http.StatusOK, []byte("ok\n")
	destination := app.namespace
	if app.target != "" {
		status, body, destination = app.forward(request.Context())
	}
	if app.failEvery > 0 && number%app.failEvery == 0 {
		status = http.StatusServiceUnavailable
		body = []byte("deliberate application failure\n")
	}
	app.mu.Lock()
	app.state.Processed++
	app.mu.Unlock()
	writer.Header().Set("X-HALO-Namespace", destination)
	writer.WriteHeader(status)
	_, _ = writer.Write(body)
}

func (app *application) forward(ctx context.Context) (int, []byte, string) {
	request, err := http.NewRequestWithContext(ctx, http.MethodGet, app.target, nil)
	if err != nil {
		return http.StatusBadGateway, []byte(err.Error()), ""
	}
	app.mu.Lock()
	app.caller.AttemptsStarted++
	app.caller.Open++
	app.mu.Unlock()
	started := time.Now()
	response, callErr := app.client.Do(request)
	status, body, destination := http.StatusBadGateway, []byte("downstream failed\n"), ""
	if callErr == nil {
		status = response.StatusCode
		destination = response.Header.Get("X-HALO-Namespace")
		body, callErr = io.ReadAll(io.LimitReader(response.Body, 1024*1024))
		response.Body.Close()
	}
	failed := callErr != nil || status >= 500
	app.mu.Lock()
	defer app.mu.Unlock()
	app.caller.Open--
	app.caller.DurationSeconds += time.Since(started).Seconds()
	if failed {
		app.caller.Failed++
	} else {
		app.caller.Succeeded++
	}
	if net.ParseIP(destination) == nil || (len(app.outcomes) >= 4096 && app.outcomes[destination].NamespaceIP == "") {
		app.caller.PathCoverageComplete = false
		app.caller.UnattributedCompleted++
	} else {
		item := app.outcomes[destination]
		item.NamespaceIP = destination
		if failed {
			item.Failed++
		} else {
			item.Succeeded++
		}
		app.outcomes[destination] = item
	}
	return status, body, destination
}

func (app *application) publish(ctx context.Context, filename string) {
	ticker := time.NewTicker(100 * time.Millisecond)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
			app.writeSnapshot(filename)
		}
	}
}

func (app *application) writeSnapshot(filename string) {
	app.fileMu.Lock()
	defer app.fileMu.Unlock()
	app.mu.Lock()
	state := app.state
	state.ObservedAt = float64(time.Now().UnixNano()) / 1e9
	if app.target != "" {
		caller := app.caller
		caller.Outcomes = make([]outcome, 0, len(app.outcomes))
		for _, item := range app.outcomes {
			caller.Outcomes = append(caller.Outcomes, item)
		}
		state.Sources = []source{caller}
	}
	app.mu.Unlock()
	payload, err := json.Marshal(state)
	if err != nil {
		log.Print(err)
		return
	}
	if err = os.MkdirAll(filepath.Dir(filename), 0755); err != nil {
		log.Print(err)
		return
	}
	temporary := filename + ".tmp"
	if err = os.WriteFile(temporary, payload, 0644); err == nil {
		err = os.Rename(temporary, filename)
	}
	if err != nil {
		log.Print(fmt.Errorf("provider snapshot: %w", err))
	}
}
