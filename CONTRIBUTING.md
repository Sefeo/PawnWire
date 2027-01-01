# Contributing to PawnWire

Thank you for helping. This page shows where things are and how to check a change.

## Get the code

Clone the repository. A clone holds everything. An install holds only the product, so a game project never gets test code.

You need Windows, Python 3, Git and a [matching Unreal Engine installation](docs/install.md#choosing-an-engine). Use a separate test project for each engine minor.

## Product and development tools

| Folder or file | What it is | In an install |
|---|---|---|
| `PawnWire/` | The Unreal plugin | Yes |
| `cli/`, `pw.cmd` | The command line tool | Yes |
| `skills/` | Guides for agents that use PawnWire | Yes |
| `install/` | Scripts that stage the plugin and the clip reader, and [the list of what an install holds](install/product.txt) | Yes |
| `examples/` | Sample adapters and cases | No |
| `tools/` | Test projects, the warm editor, rehearsals, the public export | No |
| `tests/` | Offline tests, live tests, test fixtures, benchmarks | No |
| `docs/` | Guides and records | No |
| `.github/` | The checks that GitHub runs | No |

[tests/test_contents.py](tests/test_contents.py) checks this line. The one list of what an install holds is [install/product.txt](install/product.txt). A product file must not name a path outside that list. `pyproject.toml` builds the package from the same list, and [tests/test_install_wheel.py](tests/test_install_wheel.py) compares the two. It needs [uv](https://docs.astral.sh/uv/) and is skipped without it. GitHub installs a fixed version of uv for it, and `tests.offline` names every skipped test with the reason.

## Check a change

Run the offline tests first. They need no Unreal and take well under a minute.

```powershell
py -3 -m tests.offline
```

Name modules to run fewer, such as `py -3 -m tests.offline test_motion test_pw`. [tests/README.md](tests/README.md) says which modules fit your change.

After you edit a document, check its links and PawnWire commands:

```powershell
py -3 tools/check_docs.py
```

It reports a broken link, a public document that links to a private file, a missing heading and a command or option that the CLI does not know. Add `--all` to read every tracked Markdown file.

GitHub runs this check, the offline tests and the export scan on each push and pull request. See [checks.yml](.github/workflows/checks.yml).

## Check it in Unreal

Read [Running playtests](docs/dev/playtests.md) first. The rule is one editor, kept open. Create a test project once:

```powershell
./tools/New-TestHost.ps1 -EngineRoot 'E:\Unreal Engine\UE_5.9' -Destination "$HOME\Documents\PWTest" -Full -WithMCP
```

Then build, open the editor and run your checks:

```powershell
py -3 -m tests.warm --open --build --engine 'E:\Unreal Engine\UE_5.9' --project "$HOME\Documents\PWTest" surface_live pie
```

Run more checks in the same editor with `py -3 -m tests.warm surface_live`. Close it with `py -3 -m tests.warm --close`. Change `E:\Unreal Engine\UE_5.9` to your engine folder. On 5.7 replace `-WithMCP` with `-WithMCP:$false` and use the [local reset instructions](docs/dev/playtests.md).

The test project gets the test fixtures from `tests/native/`. A plugin built this way is for testing only. Never share it.

## Compile without test code

A test host compiles extra code. Before a release, also compile what users get, on every supported engine minor. This opens no editor. `$look` is a new folder outside the repository.

```powershell
New-Item -ItemType Directory "$look\Plugins" | Out-Null
[IO.File]::WriteAllText("$look\Look.uproject", '{"FileVersion":3,"EngineAssociation":"5.9","Plugins":[{"Name":"PawnWire","Enabled":true}]}')
./install/Stage-Profile.ps1 -Destination "$look\Plugins\PawnWire" -Profile Both
& "$engine\Engine\Build\BatchFiles\Build.bat" UnrealEditor Win64 Development "-Project=$look\Look.uproject" "-Log=$look\ubt.txt" -WaitMutex -NoHotReloadFromIDE
```

Change `5.9` with `$engine`. Leave out `-TestHost`, and check that no `TestHost.marker` was copied. First make sure that no other build or editor is running on the PC, also from another chat. On the test PC one version took 2 to 5 minutes and about 3 GB.

## Rehearse a release

Start with [Versioning PawnWire](docs/dev/versioning.md) to choose the release number, check compatibility and match the tag to the wheel. Follow the same guide when proposing a change to a supported interface.

Build from a fresh checkout. The root `.gitattributes` keeps text at LF and Windows command launchers at CRLF. An existing working tree may still contain files written before those rules. Verify the wheel with `py -3 -m tests.offline test_install_wheel` and compare the final SHA-256 with the rehearsed artifact.

These scripts check the exact files before they are published. All but the first block need Unreal Engine. Set `$engine` to its folder, and use new folders outside the repository.

[Test-Distribution.ps1](tools/Test-Distribution.ps1) installs the release wheel into new C++ and Blueprint projects, then updates it, changes its modules and removes it. It needs [uv](https://docs.astral.sh/uv/), an earlier wheel for the update, and 15 GB free. Each step can be run on its own with `-Step`, so that you can check something in Unreal between two steps. A step that did not run is open, never passed.

```powershell
./tools/Test-Distribution.ps1 -Destination $rehearsal -Wheel $wheel -EarlierWheel $earlier -EngineRoot $engine
```

```powershell
py -3 tools/rehearsal.py list --destination $rehearsal
```

For a resumable qualification, use a **new** destination and a clean source snapshot matching the candidate wheel. Keep the seed and candidate in separate folders. The following checks a registered engine and both installers before any build. Run the steps in batches so you can inspect and cook each profile before replacing it.

```powershell
py -3 tools/rehearsal.py freeze --destination $run --source $snapshot --engine $engine --wheel $wheel --earlier $earlier
py -3 tools/rehearsal.py run --destination $run cpp-install cpp-update cpp-shipping prebuilt bp-install
py -3 tools/rehearsal.py list --destination $run
```

Check each exit before continuing. `list` verifies the frozen inputs, project trees, clip store, reports and logs and suggests the next scripted step. Exit 3 means work remains. Select `shipping-adapters` explicitly. A named batch reports only that batch. Keep build and editor logs outside the destination for any separate work. Use independently verified copies with isolated stores for attendance, planted faults and rebuild experiments. Changes to a frozen tree block continuation. Preserve the evidence of an interrupted mutation and start a fresh destination if recovery is uncertain. The local checksums detect accidental changes. Keep the run directory private and trusted.

Verify actual compiler selections from build output. Record manual checks separately, including live access, physical input, examples, Shipping cooks and reading shared clips on Windows without Unreal.

[Test-Shipping.ps1](tools/Test-Shipping.ps1) cooks a game from one of those projects and looks for PawnWire and its adapters in it:

```powershell
./tools/Test-Shipping.ps1 -EngineRoot $engine -Project "$rehearsal\Cpp game" -Destination $cook
```

[Test-RehearsalInputs.ps1](tools/Test-RehearsalInputs.ps1) says whether what goes out is still what was rehearsed:

```powershell
./tools/Test-RehearsalInputs.ps1 -Rehearsal $rehearsal -EngineRoot $engine -Wheel $wheel
```

A shorter check builds a Shipping game without a cook, with every example adapter in it, and then plants one reference without the limit to the editor:

```powershell
py -3 tools/rehearsal.py run --destination $shipping --wheel $wheel --engine $engine shipping-adapters
```

[compare_releases.py](tools/compare_releases.py) lists every difference between two folders or two wheels. This needs no Unreal:

```powershell
py -3 tools/compare_releases.py $old $new --expect 1.0.0-rc.1=1.0.0 --expect 1.0.0rc1=1.0.0
```

This example leaves the integer `Version` change visible for review. Check it in the plugin descriptor. A blanket replacement of a single digit could hide unrelated changes.

## Benchmarks

[Benchmarking](docs/dev/benchmarking.md) explains how to launch, count and report a run. The rules for results that the README may quote are in [AGENTS.md](AGENTS.md), and the results are in [Benchmarks.md](Benchmarks.md).
