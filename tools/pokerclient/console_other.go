//go:build !windows && !darwin && !android

package main

func prepareConsole() error  { return nil }
func focusConsole()          {}
func showStartupError(error) {}
