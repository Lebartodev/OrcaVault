# Building OrcaVault

For installation, use the [latest release](https://github.com/Lebartodev/OrcaVault/releases/latest) and follow the [English](../README.md#install) or [Russian](../README.ru.md#установка) guide.

## Local checks

Use CPython 3.12 and Node.js 24.22.1. The Linux runner pins Python 3.12.14 and the Windows runner pins 3.12.10, the available Windows build in [GitHub Actions](../.github/workflows/checks.yml). Run these commands from the repository root with `python` and `node` on PATH. The plugin and portable checks require no third-party packages.

```sh
python -B -X utf8 ui/build.py
python -B -X utf8 tests/check.py
```

The first command builds `dist/orcavault.py`. The second runs JavaScript checks, Python tests with temporary profiles and a local Moonraker simulator, legacy ZIP verification and a fresh plugin build. Windows also runs the legacy installer and upgrade tests. The browser test is syntax-checked only. The ZIP and Plugin Hub builds are excluded from GitHub Releases.

## Publish a stable version

1. Set `VERSION` in [ui/assets.py](../ui/assets.py). Add `releases/vX.Y.Z.md` with changes since the last release, upgrade steps, limitations and the scope of testing. Update both user guides.
2. Run the checks above, then `python -B -X utf8 tests/release.py vX.Y.Z` with the actual version. The script compares the file with a fresh bundle, validates the tag and prepares notes and a SHA-256 checksum in `dist/`.
3. Commit the sources and notes. Push to `main` and check the [workflow result](https://github.com/Lebartodev/OrcaVault/actions/workflows/checks.yml). Test installation, upgrade and removal in an isolated OrcaSlicer configuration. Record any manual tests still outstanding.
4. From the tested commit, run `git tag vX.Y.Z` followed by `git push origin vX.Y.Z`. **Pushing the tag publishes a release** if all checks pass. Branch pushes, pull requests and manual workflow runs only run checks.
5. Confirm that the release points at the tested commit and download both assets. Compare the digest with the local build and the release notes. Keep existing release tags intact.

Both Ubuntu and Windows run the checks with read-only repository access. On a tag push, Ubuntu also rebuilds the preceding version from Git history and tests an upgrade with a queued edit before uploading the release file. To repeat that check locally, run `python -B -X utf8 -m tests.previous_release path/to/previous/orcavault.py` with a trusted previous build. This command executes the supplied plugin in the simulated host. The publish job downloads the tested artifact, verifies the checksum and uses GitHub’s workflow token to attach only `orcavault.py` and `orcavault.py.sha256`. No personal token or printer credentials are required.

If publication is interrupted, check the tag and any draft or published release before retrying. Re-run failed jobs only when no release exists for the tag. Never overwrite an existing asset with different bytes. Publish a new version instead.

## Verify a download

Run in the directory containing both assets.

**Windows PowerShell**

```powershell
(Get-FileHash .\orcavault.py -Algorithm SHA256).Hash -eq ((Get-Content .\orcavault.py.sha256) -split '\s+')[0]
```

**Linux**

```sh
sha256sum --check orcavault.py.sha256
```

Expect `True` or `orcavault.py: OK`. If verification fails, discard the download and check the release before installing.
