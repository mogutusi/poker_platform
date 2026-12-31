//go:build !android

package main

import "errors"

func androidObserve(*Client)  {}
func androidHome() string     { return "" }
func androidPackage() string  { return "" }
func installAPK(string) error { return errors.New("Android installer unavailable") }
