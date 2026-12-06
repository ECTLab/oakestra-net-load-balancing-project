package balancing

// Report and Update reserve the worker's upward and downward contracts.
// Measurements and weights are deliberately not defined in this revision.
type Report struct{}
type Update struct{}

type Controller interface {
	Report() Report
	Apply(Update)
}

// Halo is a control-plane scaffold; it does not select packet destinations.
type Halo struct{}

func (*Halo) Report() Report { return Report{} }
func (*Halo) Apply(Update)   {}

// Control follows the same explicit class selection as Default (Random).
var Control Controller = &Halo{}
