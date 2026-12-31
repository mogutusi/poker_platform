//go:build !darwin && !android

package main

import "poker_platform/tools/pokerclient/internal/vault"

func promptProfile(home, site string, rebind bool) (*vault.Profile, error) {
	return vault.Prompt(home, site, rebind)
}

func rebindProfile(home, site string) (*vault.Profile, error) {
	focusConsole()
	return vault.Rebind(home, site)
}
