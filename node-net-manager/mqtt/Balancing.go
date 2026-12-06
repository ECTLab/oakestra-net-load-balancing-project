package mqtt

import (
	"NetManager/balancing"
	"NetManager/logger"
	"encoding/json"

	mqtt "github.com/eclipse/paho.mqtt.golang"
)

// PublishBalancingReport uses the existing worker MQTT client and node prefix.
// For now it is called once after each successful connection. A measurement
// window producer can call it later; no sampling timer is introduced here.
func (netmqtt *NetMqttClient) PublishBalancingReport() {
	payload, err := json.Marshal(balancing.Control.Report())
	if err != nil {
		logger.ErrorLogger().Printf("Balancing report: %v", err)
		return
	}
	if err := netmqtt.PublishToBroker("balancing/report", string(payload)); err != nil {
		logger.ErrorLogger().Printf("Balancing report: %v", err)
	}
}

func balancingUpdateHandler(_ mqtt.Client, message mqtt.Message) {
	var update *balancing.Update
	if err := json.Unmarshal(message.Payload(), &update); err != nil || update == nil {
		logger.ErrorLogger().Print("Invalid balancing update; keeping the current selector")
		return
	}
	balancing.Control.Apply(*update)
}
