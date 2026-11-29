package inventory

import (
	"fmt"
	"net/http"
)

// Item is a stocked product.
type Item struct {
	SKU   string
	Count int
}

// Store keeps stock levels in memory.
type Store struct {
	items map[string]*Item
}

// Reserve decrements stock for a SKU.
func (s *Store) Reserve(sku string, n int) error {
	item, ok := s.items[sku]
	if !ok || item.Count < n {
		return fmt.Errorf("insufficient stock for %s", sku)
	}
	item.Count -= n
	return nil
}

func handleReserve(w http.ResponseWriter, r *http.Request) {
	store := NewStore()
	_ = store.Reserve(r.URL.Query().Get("sku"), 1)
}

// NewStore creates an empty store.
func NewStore() *Store {
	return &Store{items: map[string]*Item{}}
}

func Routes() {
	http.HandleFunc("/inventory/reserve", handleReserve)
}
