package balancing

type Weight struct {
	ID          string  `json:"id"`
	NamespaceIP string  `json:"namespace_ip"`
	InstanceIP  string  `json:"instance_ip"`
	Weight      float64 `json:"weight"`
}

type WeightRow struct {
	Service   string   `json:"service"`
	ServiceIP string   `json:"service_ip"`
	SourceIP  string   `json:"source_ip"`
	Status    string   `json:"status"`
	Weights   []Weight `json:"weights"`
}

// Update reads the selection part of a complete, atomic worker snapshot.
// NodeEngine independently reads its probe targets from the same MQTT message.
// Once managed, an expired HALO service does not silently switch to Random.
type Update struct {
	Schema      int         `json:"schema"`
	Epoch       string      `json:"epoch"`
	Sequence    uint64      `json:"sequence"`
	GeneratedAt float64     `json:"generated_at"`
	ValidUntil  float64     `json:"valid_until"`
	Rows        []WeightRow `json:"rows"`
}
