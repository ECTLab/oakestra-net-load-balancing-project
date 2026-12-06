package main

import (
	"encoding/json"
	"fmt"
	"log"
	"net/http"
)

func calculate(value int) int {
	adjusted := value + 1
	return adjusted * 2
}

func demoHandler(w http.ResponseWriter, r *http.Request) {
	result := calculate(4)
	result++
	fmt.Printf("Go debug test: %d\n", result)
	w.Header().Set("Content-Type", "application/json")
	json.NewEncoder(w).Encode(map[string]int{"result": result})
}

func main() {
	http.HandleFunc("/debug-demo", demoHandler)
	log.Println("Go demo ready: http://localhost:18080/debug-demo")
	log.Fatal(http.ListenAndServe("localhost:18080", nil))
}
