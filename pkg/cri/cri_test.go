//go:build !windows

/*
   Copyright The containerd Authors.

   Licensed under the Apache License, Version 2.0 (the "License");
   you may not use this file except in compliance with the License.
   You may obtain a copy of the License at

       http://www.apache.org/licenses/LICENSE-2.0

   Unless required by applicable law or agreed to in writing, software
   distributed under the License is distributed on an "AS IS" BASIS,
   WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
   See the License for the specific language governing permissions and
   limitations under the License.
*/

package cri

import (
	"context"
	"os"
	"path/filepath"
	"testing"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"

	criconfig "github.com/containerd/containerd/pkg/cri/config"
	"github.com/containerd/containerd/pkg/deprecation"
	"github.com/containerd/containerd/plugin"
	"github.com/containerd/containerd/services/warning"
)

type fakeWarningService struct{}

func (fakeWarningService) Emit(context.Context, deprecation.Warning) {}

func (fakeWarningService) Warnings() []warning.Warning { return nil }

func TestInitCRIServiceStateDirPermissions(t *testing.T) {
	for _, tc := range []struct {
		name string
		// existingPerm is the mode of a state dir left behind by an older
		// release; zero means the directory does not exist yet.
		existingPerm os.FileMode
	}{
		{name: "fresh install"},
		{name: "upgrade from 0755", existingPerm: 0755},
	} {
		tc := tc
		t.Run(tc.name, func(t *testing.T) {
			ctx := context.Background()
			base := t.TempDir()
			root := filepath.Join(base, "root")
			state := filepath.Join(base, "state")

			plugins := plugin.NewPluginSet()
			warnReg := &plugin.Registration{
				Type: plugin.WarningPlugin,
				ID:   plugin.DeprecationsPlugin,
				InitFn: func(*plugin.InitContext) (interface{}, error) {
					return fakeWarningService{}, nil
				},
			}
			require.NoError(t, plugins.Add(warnReg.Init(plugin.NewContext(ctx, warnReg, plugins, root, state))))

			criReg := &plugin.Registration{Type: plugin.GRPCPlugin, ID: "cri"}
			ic := plugin.NewContext(ctx, criReg, plugins, root, state)
			config := criconfig.DefaultConfig()
			ic.Config = &config

			if tc.existingPerm != 0 {
				require.NoError(t, os.MkdirAll(ic.State, tc.existingPerm))
				require.NoError(t, os.Chmod(ic.State, tc.existingPerm))
			}

			// The test context does not provide the containerd services the
			// CRI plugin depends on, so initialization fails after the state
			// directory has been set up.
			_, err := initCRIService(ic)
			require.ErrorContains(t, err, "failed to create containerd client")

			fi, err := os.Stat(ic.State)
			require.NoError(t, err)
			assert.Equal(t, os.FileMode(0700), fi.Mode().Perm(), "unexpected permissions on %s", ic.State)
		})
	}
}
