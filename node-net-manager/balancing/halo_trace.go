// HALO, edge level: the weight log.
//
// Where it runs: in the NetManager process on every worker node, called by halo.go.
// Used for: saving every weight that arrives from the cluster manager as a CSV
// row, to follow an experiment. It is on only while traceDir exists.

package balancing

import (
	"encoding/csv"
	"log"
	"os"
	"path/filepath"
	"strconv"
	"sync"
	"time"
)

const traceDir = "/var/log/oakestra/halo"

var traceFields = []string{"time", "update_sequence", "generated_at", "valid_until", "result", "service",
	"source_ip", "status", "destination", "namespace_ip", "weight", "previous_weight", "change"}

// weightTrace remembers the last installed weights, so each row shows its change.
type weightTrace struct {
	mu       sync.Mutex
	previous map[string]map[string]float64 // Row key -> destination ID -> weight.
}

// record appends one row per source and destination; a write error never stops balancing.
func (t *weightTrace) record(directory string, update Update, installErr error) {
	if info, err := os.Stat(directory); err != nil || !info.IsDir() {
		return
	}
	t.mu.Lock()
	defer t.mu.Unlock()
	number := func(value float64) string { return strconv.FormatFloat(value, 'f', -1, 64) }
	result := "installed"
	if installErr != nil {
		result = installErr.Error()
	}
	prefix := []string{number(unixSeconds(time.Now())), strconv.FormatUint(update.Sequence, 10),
		number(update.GeneratedAt), number(update.ValidUntil), result}
	current := make(map[string]map[string]float64, len(update.Rows))
	var rows [][]string
	for _, row := range update.Rows {
		key := rowKey(row.SourceIP, row.ServiceIP)
		before, now := t.previous[key], make(map[string]float64, len(row.Weights))
		add := func(item Weight) {
			rows = append(rows, append(append([]string(nil), prefix...), row.Service, row.SourceIP, row.Status,
				item.ID, item.NamespaceIP, number(item.Weight), number(before[item.ID]), number(item.Weight-before[item.ID])))
		}
		for _, item := range row.Weights {
			now[item.ID] = item.Weight
			add(item)
		}
		for id := range before { // A destination that left the row now has weight zero.
			if _, kept := now[id]; !kept {
				add(Weight{ID: id})
			}
		}
		current[key] = now
	}
	if installErr == nil {
		t.previous = current
	}
	if err := appendRows(filepath.Join(directory, "worker-weights.csv"), rows); err != nil {
		log.Printf("HALO trace write failed: %v", err)
	}
}

func appendRows(filename string, rows [][]string) error {
	file, err := os.OpenFile(filename, os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0o644)
	if err != nil {
		return err
	}
	defer file.Close()
	info, err := file.Stat()
	if err != nil {
		return err
	}
	writer := csv.NewWriter(file)
	if info.Size() == 0 {
		_ = writer.Write(traceFields)
	}
	return writer.WriteAll(rows)
}
