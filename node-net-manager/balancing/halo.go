package balancing

// Report and Update reserve the worker's upward and downward contracts.
// Measurements and weights are deliberately not defined in this revision.
type Report struct{}
type Update struct{}

type Controller interface {
	Algorithm
	Report() Report
	Apply(Update)
	SendToCluster(func(Report))
}

// Halo holds the worker hooks and reuses Random for destination selection.
type Halo struct{ Random }

func (*Halo) Report() Report { return Report{} }
func (*Halo) Apply(Update)   {}

// SendToCluster does not wait for the transport or the cluster's calculation.
func (h *Halo) SendToCluster(send func(Report)) {
	if send != nil {
		go func() { send(h.Report()) }()
	}
}

// Control follows the same explicit class selection as Default (Random).
var Control Controller = &Halo{}
