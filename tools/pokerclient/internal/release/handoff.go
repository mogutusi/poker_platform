package release

import (
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
)

const waitingEnv = "POKER_CLIENT_WAITING_PARENT"

type handoff struct {
	receiptHash string
	trial       bool
}

func (c *Client) queue(d descriptor, receipt []byte, trial bool) error {
	if _, err := verifiedProgram(c.binary(d), d); err != nil {
		return err
	}
	if !c.next.CompareAndSwap(nil, &handoff{digest(receipt), trial}) {
		return errors.New("launcher already queued")
	}
	return ErrRestart
}

// RunNext consumes at most one queued restart, after the old Wails event loop
// and WebView have closed. Keep Start.cmd waiting for the child's lifetime.
func (c *Client) RunNext() error {
	next := c.next.Swap(nil)
	if next == nil {
		return nil
	}
	cmd, err := c.nextCommand(next, os.Args[1:])
	if err != nil {
		return err
	}
	if runtime.GOOS == "darwin" && c.platform() == "darwin-"+runtime.GOARCH {
		if err := cmd.Start(); err != nil {
			return err
		}
		return cmd.Process.Release()
	}
	if c.platform() != target || runtime.GOOS != "windows" || runtime.GOARCH != "amd64" {
		return errors.New("Windows x64 launcher update requires Windows x64")
	}
	return cmd.Run()
}

func (c *Client) nextCommand(next *handoff, args []string) (*exec.Cmd, error) {
	// Files may have changed while Wails shut down. Revalidate the exact
	// selected receipt, the rollback floor and the EXE immediately before use.
	active, err := c.receipt()
	if err != nil {
		return nil, err
	}
	raw := active
	if next.trial {
		raw, err = boundedRead(filepath.Join(c.Dir, "trial-"+next.receiptHash+".json"), maxMetadata)
		if err != nil {
			return nil, err
		}
		// This process already consumed the user's -rebind request. Only a
		// dispatch to an installed version should forward the original flag.
		args = nil
	}
	if digest(raw) != next.receiptHash {
		return nil, errors.New("queued release changed during shutdown")
	}
	_, d, err := verifyTarget(raw, c.PublicKey, c.platform())
	if err != nil {
		return nil, err
	}
	if next.trial {
		if err = c.newer(active, d); err != nil {
			return nil, err
		}
	}
	program := c.binary(d)
	current, err := os.Executable()
	if err != nil || strings.EqualFold(filepath.Clean(current), program) ||
		d.ExeVersion <= c.ExeVersion || d.Seq < c.SeedSeq {
		return nil, errors.New("launcher version does not match the signed executable")
	}
	if _, err = verifiedProgram(program, d); err != nil {
		return nil, err
	}
	if d.Target == "darwin-arm64" || d.Target == "darwin-amd64" {
		if err := writeMacBundle(program, d.ExeVersion); err != nil {
			return nil, err
		}
		args = nil
	}
	cmd := exec.Command(program, args...)
	cmd.Stdin, cmd.Stdout, cmd.Stderr = os.Stdin, os.Stdout, os.Stderr
	for _, item := range os.Environ() {
		name, _, _ := strings.Cut(item, "=")
		if !strings.EqualFold(name, trialEnv) && !strings.EqualFold(name, waitingEnv) {
			cmd.Env = append(cmd.Env, item)
		}
	}
	cmd.Env = append(cmd.Env, waitingEnv+"=1")
	if next.trial {
		cmd.Env = append(cmd.Env, trialEnv+"="+next.receiptHash)
	}
	return cmd, nil
}
