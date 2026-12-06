package proxy

import (
	"NetManager/TableEntryCache"
	"NetManager/balancing"
	"net/netip"
	"sync/atomic"
	"testing"
)

type selectorProbe struct {
	calls atomic.Int64
	index atomic.Int64
}

func (*selectorProbe) Name() string { return "test-proxy-hook" }
func (p *selectorProbe) Pick(netip.Addr, []TableEntryCache.TableEntry) int {
	p.calls.Add(1)
	return int(p.index.Load())
}
func (*selectorProbe) Reset(string)  {}
func (*selectorProbe) Forget(string) {}

var probeSelector = &selectorProbe{}

func init() { balancing.Register(probeSelector) }

func TestRegisteredAlgorithmOnlyChoosesNewFlows(t *testing.T) {
	probeSelector.calls.Store(0)
	probeSelector.index.Store(1)
	if err := balancing.Configure(probeSelector.Name()); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = balancing.Configure("") })
	dp := getFakeDatapath()
	environment := dp.environment.(*FakeEnv)
	replica := tableEntry("serverapp", nodeCIP, otherNsIP, otherNsIPv6,
		serverVIP, serverVIPv6, otherInstIP, otherInstIPv6)
	replica.Instancenumber = 1
	environment.replaceJob(t, fixtureEntries[1].JobName, fixtureEntries[1], replica)
	if node := translate(t, dp, buildTestPacketV4(t, clientNsIP, serverVIP, 40000, 443)); node != nodeCIP {
		t.Fatalf("registered selector was bypassed: got %s", node)
	}
	probeSelector.index.Store(0)
	environment.replaceJob(t, fixtureEntries[1].JobName, fixtureEntries[1], replica)
	if node := translate(t, dp, buildTestPacketV4(t, clientNsIP, serverVIP, 40000, 443)); node != nodeCIP {
		t.Fatal("table refresh moved an established flow")
	}
	if probeSelector.calls.Load() != 1 {
		t.Fatal("an existing flow called the selector again")
	}
	if node := translate(t, dp, buildTestPacketV4(t, clientNsIP, serverVIP, 40001, 443)); node != nodeBIP {
		t.Fatal("a new flow did not use the current selection")
	}
	probeSelector.index.Store(99)
	packet := parseTestPacket(t, buildTestPacketV4(t, clientNsIP, serverVIP, 40002, 443))
	if _, _, _, ok := dp.outgoingProxy(&packet); ok {
		t.Fatal("invalid algorithm output fell back to another destination")
	}
}
