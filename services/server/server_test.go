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

package server

import (
	"os"
	"path/filepath"
	"runtime"
	"testing"

	srvconfig "github.com/containerd/containerd/services/server/config"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
)

const testPath = "/tmp/path/for/testing"

func TestCreateTopLevelDirectoriesErrorsWithSamePathForRootAndState(t *testing.T) {
	path := testPath
	err := CreateTopLevelDirectories(&srvconfig.Config{
		Root:  path,
		State: path,
	})
	assert.EqualError(t, err, "root and state must be different paths")
}

func TestCreateTopLevelDirectoriesWithEmptyStatePath(t *testing.T) {
	statePath := ""
	rootPath := testPath
	err := CreateTopLevelDirectories(&srvconfig.Config{
		Root:  rootPath,
		State: statePath,
	})
	assert.EqualError(t, err, "state must be specified")
}

func TestCreateTopLevelDirectoriesWithEmptyRootPath(t *testing.T) {
	statePath := testPath
	rootPath := ""
	err := CreateTopLevelDirectories(&srvconfig.Config{
		Root:  rootPath,
		State: statePath,
	})
	assert.EqualError(t, err, "root must be specified")
}

func TestCreateTopLevelDirectoriesPermissions(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("POSIX permission bits are not applicable on Windows")
	}

	for _, tc := range []struct {
		name string
		// existingPerm is the mode of directories left behind by an older
		// release; zero means the directories do not exist yet.
		existingPerm os.FileMode
	}{
		{name: "fresh install"},
		{name: "upgrade from 0711", existingPerm: 0711},
	} {
		tc := tc
		t.Run(tc.name, func(t *testing.T) {
			base := t.TempDir()
			// CreateTopLevelDirectories exports the temp dir through the
			// environment; restore the original values once the test is done.
			for _, env := range []string{"TMPDIR", "TEMP", "TMP"} {
				t.Setenv(env, os.Getenv(env))
			}

			config := &srvconfig.Config{
				Root:    filepath.Join(base, "root"),
				State:   filepath.Join(base, "state"),
				TempDir: filepath.Join(base, "tmp"),
			}
			if tc.existingPerm != 0 {
				for _, dir := range []string{config.Root, config.State, config.TempDir} {
					require.NoError(t, os.Mkdir(dir, tc.existingPerm))
					require.NoError(t, os.Chmod(dir, tc.existingPerm))
				}
			}

			require.NoError(t, CreateTopLevelDirectories(config))

			for _, dir := range []string{config.Root, config.TempDir} {
				fi, err := os.Stat(dir)
				require.NoError(t, err)
				assert.Equal(t, os.FileMode(0700), fi.Mode().Perm(), "unexpected permissions on %s", dir)
			}

			if tc.existingPerm != 0 {
				// The state dir must stay traversable to support userns-remapped containers.
				fi, err := os.Stat(config.State)
				require.NoError(t, err)
				assert.Equal(t, tc.existingPerm, fi.Mode().Perm(), "unexpected permissions on %s", config.State)
			}
		})
	}
}
