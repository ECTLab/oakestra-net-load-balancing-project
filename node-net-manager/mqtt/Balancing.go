package mqtt

import (
	"NetManager/balancing"
	"NetManager/logger"
	"encoding/json"

	mqtt "github.com/eclipse/paho.mqtt.golang"
)

func balancingUpdateHandler(_ mqtt.Client, message mqtt.Message) {
	var update *balancing.Update
	if err := json.Unmarshal(message.Payload(), &update); err != nil || update == nil {
		logger.ErrorLogger().Print("Invalid balancing update; keeping the current selector")
		return
	}
	balancing.Control.Apply(*update)
}
