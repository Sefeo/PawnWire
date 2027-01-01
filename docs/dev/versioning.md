# Versioning PawnWire

Change the product version when preparing a release. During development, identify a build by its Git commit and the SHA-256 of its wheel. Record the target milestone separately. The [roadmap](../roadmap.md) can change until the candidate freezes.

## Choose a release number

Use Semantic Versioning (`MAJOR.MINOR.PATCH`). Compare the complete change set with the last stable release. Choose the highest level any change requires.

| Change | Release | Example starting from 1.1.0 |
|---|---|---|
| Documentation, tests or contributor tooling alone | Keep the product version | 1.1.0 |
| Fix existing behavior or improve performance without changing the supported interface | Patch | 1.1.1 |
| Add a compatible capability, optional flag or supported Unreal Engine minor | Minor | 1.2.0 |
| Break a supported interface or drop a supported engine minor | Major | 2.0.0 |

For a minor release, reset the patch to zero. For a major release, reset both lower numbers to zero.

- Repairing installation on an already supported Unreal version is a patch. Adding UE 5.7 after 1.1.0 ships with UE 5.8 support calls for 1.2.0, even if the roadmap assigned that number to another feature.
- Removing a supported CLI command, changing the meaning of a documented JSON field or making an existing case behave differently can break automation. Preserve the old behavior or plan a major release and document the migration.
- Keep the [compatibility commitments](../roadmap.md#in-every-version) for saved clips and cases. A major version alone does not authorize abandoning user data.

## Set the release identity

Edit [PawnWire.uplugin](../../PawnWire/PawnWire.uplugin) when cutting a release.

- **`VersionName`** is the single source of the public version. The CLI, installer and [wheel configuration](../../pyproject.toml) read it. Do not hardcode another product version in source.
- **`Version`** is Unreal's integer plugin revision. Increment it once for each new release identity, including each new RC and the stable build. Keep it unchanged for repeated local builds of the same identity. Never reset it at a major or minor boundary.
- **`FileVersion`** describes Unreal's descriptor format. Leave it alone for PawnWire releases.

| Where | Candidate | Stable |
|---|---|---|
| `VersionName` | `1.1.0-rc.1` | `1.1.0` |
| Git tag | `v1.1.0-rc.1` | `v1.1.0` |
| GitHub release | PawnWire 1.1.0 RC1 | PawnWire 1.1.0 |
| Python package | `1.1.0rc1` | `1.1.0` |
| Wheel | `pawnwire-1.1.0rc1-py3-none-any.whl` | `pawnwire-1.1.0-py3-none-any.whl` |

The build backend normalizes the Python spelling. Use the actual filename in every download URL.

## Check compatibility separately

Product versions identify releases. Each interface has its own compatibility rules. Consult [WireVersions.h](../../PawnWire/Source/PawnWire/Public/WireVersions.h) before changing a number. An engine backport alone requires no interface bump.

| Interface | Decision |
|---|---|
| Live protocol | Raise the C++ and Python constants together if either older side could misread a message. An optional field or new operation alone needs no bump. |
| Clip schema | Change it when the stored format requires different interpretation. Update the writer and both readers. Every clip is written in schema 4, and a recovered one in schema 5. Schemas 1 to 3 stay readable. Test old clips and explicit refusal of unknown formats. |
| Case format | Version 1 selects single-player cases and version 2 selects multiplayer. Preserve both. Introduce another format only with a defined reader and compatibility plan. |
| Compiled adapter | When the checked declarations change, increment `PAWNWIRE_ADAPTER_VERSION`, add the new declaration fingerprint to [the version tests](../../tests/test_versions.py) and verify stale adapters require a rebuild. Never overwrite the old fingerprint to make a test pass. |
| JSON adapter | Version the file format independently of the compiled header. Preserve existing declarations or provide a tested migration. |

For each changed interface, test a compatible pair and an incompatible pair. Verify that a rejected live request sends no gameplay input.

## Cut and verify a release

1. Start at `-rc.1` for each target version. Freeze features and keep unrelated development on a separate branch. Document user-visible changes, affected engine versions and migration steps in the [changelog](../../CHANGELOG.md).
2. Set the descriptor fields. Check the tag and wheel URL in the [README](../../README.md), [agent setup](../agent-setup.md) and [installation guide](../install.md). Keep historical validation records intact.
3. Run the focused checks below with Python and uv installed. A skipped wheel test leaves packaging unverified.

```powershell
py -3 -m tests.offline test_versions test_install_wheel
py -3 tools/check_docs.py
```

4. [Compile without test code](../../CONTRIBUTING.md#compile-without-test-code) on every supported engine minor. Test hosts define `PW_TEST_HOST`, so their builds never show what users compile.
5. Run the full offline suite and [rehearse the release](../../CONTRIBUTING.md#rehearse-a-release). Record the commit, tested engine builds, wheel filename and SHA-256. Verify a fresh install, an update preserving a saved clip, the version reported by `doctor`, and removal. One full rehearsal on the newest engine is enough. Repeat an older minor, or a test that already passed, only if something it covers changed since, and say what was not repeated.
6. Go through [Before anything leaves the PC](#before-anything-leaves-the-pc).
7. For stable, remove the RC suffix, advance the integer revision and build again. Compare the source and wheel with the accepted RC. Account for version metadata and download links. Investigate any other difference and repeat affected checks before release.
8. Wait for publication approval. After publication, verify CI, the downloaded wheel hash and the tagged install command on a clean account before announcing.

### Before anything leaves the PC

Check each point before a push, tag or upload. Report an open one to the owner as open, never as passed.

- **Identity.** The descriptor, changelog heading, README, agent setup, installation guide and roadmap name the same version. To push unfinished work under the old number, ask the owner first: its builds report the same version as the last release.
- **Private names.** Run `tools/Export-Public.ps1 -Scan .` with the owner's list in `tools/export-private.local.txt`. Exit 2 means that private names were **not** checked. CI accepts exit 2 and cannot find them. If the list is missing, ask the owner for it.
- **Public numbers.** Compare each entry in [Benchmarks.md](../../Benchmarks.md) with the whole diff since the version it names. Rerun or remove what changed.
- **New controls.** A person has used each new button, checkbox or dialog in a visible editor. Automated panel tests do not replace this.
- **Evidence.** The validation record separates what ran on the exact release files, what relies on earlier code, and what was never tested.

### After a milestone lands on main

A squash gives `main` a commit which the milestone branch does not have. A branch that still starts from the old one then conflicts in every file both contain.

- Compare the trees: `git diff MILESTONE main` shows only intended differences.
- Start the next milestone from `main`. For a branch that already exists, `git merge-base --is-ancestor main BRANCH` must succeed. If it fails, tell the owner and the chat that works there. Move the branch before its first own commit, and never while it holds uncommitted work or a build runs from it.
- Say which milestone folders and branches are finished. The owner decides when they go.

**Never reuse a published tag or replace its wheel.** Withdraw a faulty candidate and issue the next RC for that target, such as `1.1.0-rc.2`. For an already stable release, apply the table above to choose the next version.
