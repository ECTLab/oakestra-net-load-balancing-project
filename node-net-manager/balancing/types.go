package balancing

// Report reuses balancing/report. NodeEngine publishes the telemetry kind on
// that topic; this worker publishes pings. Timestamps/delays are in seconds.
type Report struct {
	Schema   int        `json:"schema"`
	Kind     string     `json:"kind"`
	Epoch    string     `json:"epoch"`
	Sequence uint64     `json:"sequence"`
	Start    float64    `json:"start"`
	End      float64    `json:"end"`
	Paths    []PathPing `json:"paths"`
}

type PathPing struct {
	HostIP     string  `json:"host_ip"`
	RTTSeconds float64 `json:"rtt_seconds"`
	Samples    int     `json:"samples"`
	MeasuredAt float64 `json:"measured_at"`
	ValidUntil float64 `json:"valid_until"`
}

type ProbeTarget struct {
	HostIP string `json:"host_ip"`
}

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

// Update is a complete, atomic worker snapshot. Once managed, an expired HALO
// service does not silently switch to Random.
type Update struct {
	Schema      int           `json:"schema"`
	Epoch       string        `json:"epoch"`
	Sequence    uint64        `json:"sequence"`
	GeneratedAt float64       `json:"generated_at"`
	ValidUntil  float64       `json:"valid_until"`
	Rows        []WeightRow   `json:"rows"`
	Probes      []ProbeTarget `json:"probes"`
}
