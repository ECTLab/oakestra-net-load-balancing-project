package balancing

// Shared Oakestra route adapter, not an additional balancing algorithm. Read
// identities from TableEntryCache and keep the caller's original slice indexes.

import (
	"NetManager/TableEntryCache"
	"fmt"
	"net/netip"
	"sort"
	"strings"
)

// orderedReplica retains the caller's index while policies use a stable order.
// Identity comes from the existing route entry, never from a new node registry.
type orderedReplica struct {
	index    int
	id       string
	number   int
	endpoint string
}

// endpointKey uses both existing addresses; instance numbers may repeat across
// clusters and are not a sufficient destination identity on their own.
func endpointKey(namespace, instance netip.Addr) (string, bool) {
	namespace, instance = namespace.Unmap(), instance.Unmap()
	for _, address := range []netip.Addr{namespace, instance} {
		if !address.Is4() || address.IsUnspecified() || address.IsMulticast() {
			return "", false
		}
	}
	return namespace.String() + "|" + instance.String(), true
}

// orderedReplicas validates one service's routes and gives policies a stable
// replica order. An invalid/mixed group returns no candidates and no state key.
func orderedReplicas(serviceIP netip.Addr, entries []TableEntryCache.TableEntry) ([]orderedReplica, string) {
	if !serviceIP.IsValid() || len(entries) == 0 {
		return nil, ""
	}
	job := entries[0].JobName
	if job == "" {
		return nil, ""
	}
	result := make([]orderedReplica, 0, len(entries))
	seen := make(map[string]bool)
	for index := range entries {
		entry := &entries[index]
		address := TableEntryCache.InstanceAddrsOf(entry).V4
		namespace, ok := TableEntryCache.AddrFromIP(entry.Nsip)
		endpoint, validEndpoint := endpointKey(namespace, address)
		if entry.JobName != job || !validEndpoint || !ok {
			return nil, ""
		}
		id := fmt.Sprintf("%s/%d/%s/%s", job, entry.Instancenumber, address, namespace)
		if seen[id] {
			return nil, ""
		}
		seen[id] = true
		result = append(result, orderedReplica{index: index, id: id, number: entry.Instancenumber, endpoint: endpoint})
	}
	sort.Slice(result, func(i, j int) bool {
		if result[i].number != result[j].number {
			return result[i].number < result[j].number
		}
		return result[i].id < result[j].id
	})
	return result, job + "|" + serviceIP.Unmap().String()
}

// replicaSignature identifies membership changes without depending on input order.
func replicaSignature(replicas []orderedReplica) string {
	var result strings.Builder
	for _, replica := range replicas {
		result.WriteString(replica.id)
		result.WriteByte('\n')
	}
	return result.String()
}
