package main

import (
	"bytes"
	"net/http/httptest"
	"testing"
)

func TestAndroidRouteMarker(t *testing.T) {
	ui, err := loadUI(seed)
	if err != nil {
		t.Fatal(err)
	}
	for _, query := range []string{"", "?_poker_rsc=1"} {
		w := httptest.NewRecorder()
		ui.ServeHTTP(w, httptest.NewRequest("GET", "/"+query, nil))
		kind := "html"
		if query != "" {
			kind = "rsc"
		}
		if w.Code != 200 || !bytes.Equal(w.Body.Bytes(), ui.files[route{"/", kind}]) {
			t.Fatal("incorrect route", kind)
		}
	}
}
