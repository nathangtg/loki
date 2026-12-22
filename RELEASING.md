# Releasing Loki for Homebrew

The app and ZIP are released from `nathangtg/loki`. Homebrew reads `Casks/loki.rb` in the public `nathangtg/homebrew-loki` tap. The only workflow trigger is **Run workflow** on `main`. It builds the existing tag you specify or, for a new tag, the `main` commit recorded when you dispatched the run.

## One-time setup

1. Create `nathangtg/homebrew-loki` as a public repository and initialize its default branch. The workflow creates `Casks/loki.rb` on the first release; there is no need to hand-write the cask.
2. Set up the `homebrew-signing` GitHub environment on the Loki repository, restricted to deployments from `main`. Add these secrets, without pasting their contents into logs, issues, or command arguments:
   - `APPLE_CERTIFICATE_P12_B64`: Base64 of an exported **Developer ID Application** certificate with its private key.
   - `APPLE_CERTIFICATE_PASSWORD`: export password for the `.p12`.
   - `APPLE_NOTARY_KEY_B64`: Base64 of the App Store Connect API key (`.p8`) authorized to submit notarizations.
   - Environment variables (not secrets): `APPLE_NOTARY_KEY_ID` and `APPLE_NOTARY_ISSUER`.
3. Set up `homebrew-publish` for `main`. Require a reviewer if available, so you can test the signed candidate before public release. The job uses the source repository's `GITHUB_TOKEN` to create new tags and GitHub Releases. If tag rules require a maintainer to create tags, keep those rules and push the tag manually instead.
4. Set up `homebrew-tap` for `main`. Add `HOMEBREW_TAP_TOKEN`, an expiring fine-grained GitHub token with **Contents: Read and write** on `nathangtg/homebrew-loki` only. The tap's branch rules must allow the authorized cask update; do not weaken branch rules to make the workflow pass.
5. Protect release tags from movement. If release immutability is enabled, GitHub also prevents mutations after publication. Review build tool pins periodically. The workflow uses `uv` 0.14.0 because older releases are affected by [GHSA-hq85-5cpj-mr62](https://github.com/advisories/GHSA-hq85-5cpj-mr62). That version was less than seven days old when selected; review or allow it to age before the first public run.

## Release procedure

1. Merge the release changes and changelog into `main`. Choose an unused stable tag (`vX.Y.Z`, for example `v0.2.0`). You don't need to push the tag first.
2. In **Actions → Release Loki for Homebrew**, choose `main`, enter the tag, and run `verify` (the default). It builds a candidate and tests the locked arm64 wheels against macOS 15, including fresh offline installation, imports, backend startup and shutdown. This mode does not create the tag, use signing credentials, publish a release, or update the tap. Its candidate is ad hoc signed for verification only.
3. Run the same tag in `publish` mode. It builds again, Developer ID-signs, notarizes, staples, and tests the extracted signed archive on macOS 26. Check the workflow summary: if the tag does not exist and `main` advanced between runs, this run builds the newer dispatch commit. To release the exact commit from the verify run, push a tag for that commit before dispatching publish. Before approving `homebrew-publish`, download the `loki-homebrew-signed` artifact and follow the hardware checks below. The approved job creates the missing tag at the commit that built the package, publishes `Loki-X.Y.Z-macos-arm64.zip`, and then the tap job verifies the public ZIP and updates `Casks/loki.rb`. Existing tags are never moved.
4. Check the published install on a clean Apple Silicon Mac: `brew install --cask nathangtg/loki/loki`. Use the fully qualified cask so Homebrew does not resolve a different package named `loki`.

If you need to pin the release to an earlier commit on `main` or tag rules require manual creation, create and push the tag before dispatching the workflow. For example, to tag the current tip of `main` yourself:

```bash
git fetch origin main
git tag -a v0.2.0 origin/main -m "Loki 0.2.0"
git push origin refs/tags/v0.2.0
git ls-remote --exit-code --tags origin refs/tags/v0.2.0
```

## Hardware checks

- Test on macOS 15 and a current supported macOS using a clean user. Open the signed candidate from Finder without a source checkout or Terminal environment. Check Gatekeeper, first-launch Python setup, and the second launch reusing that environment.
- Grant Accessibility through System Settings, then verify that the Python child can use it for one benign action. Verify that Loki receives the microphone prompt, that **Download Voice Models** in Settings completes, and that one voice request transcribes. Check optional Screen Recording if testing vision.
- Quit from the menu, then relaunch. Confirm the backend exits when Loki quits and starts again on relaunch, without requiring port `9820`. Check one upgrade and uninstall, confirming user models and configuration survive both.
- Never remove quarantine, disable Gatekeeper, or bypass macOS permission prompts to get a candidate to pass.

## Recovery

If notarization or final verification fails, nothing should reach the tap and no new tag should be created. Check the notarization submission ID and Apple's log, fix the cause, and rerun only while the version is unpublished. If publication failed after creating the tag, leave it in place; a retry uses the same commit. If GitHub left a draft, inspect it before deciding whether to complete or remove it; the workflow never clobbers an existing release.

If the archive is public but the tap update failed, **do not rerun the release or replace the ZIP**. Fix the tap credential or access and rerun only the failed tap job from that workflow run if GitHub offers it. Alternatively, from the release-tag checkout, load the tap credential into `GH_TOKEN` using your secrets manager, then run:

```bash
bash scripts/update-homebrew-tap.sh X.Y.Z SHA256_FROM_CHECK_SIGNED_JOB
```

The script independently verifies the public ZIP against that exact digest. It skips an identical cask and refuses to overwrite a newer or conflicting version. If the published archive itself was bad, leave its bytes intact and publish a corrected version under a new tag.
