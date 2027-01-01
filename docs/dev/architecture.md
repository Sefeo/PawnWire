# How PawnWire is built

For people who change PawnWire. The folder layout and the checks are in [CONTRIBUTING.md](../../CONTRIBUTING.md). What users are promised is in [limits](../limits.md).

## Parts

```
agent or person
   │  runs
   ▼
command line (cli/, Python) ──── reads saved clips and case files without Unreal
   │  named pipe
   ▼
Unreal editor
   PawnWireBridge   live control: reads, input, plans, cases
   PawnWireRecorder history, clips, toolbar          writes clips to disk
   PawnWire         shared core: the Play world, adapters, state reading
```

| Module | Owns | Start reading at |
|---|---|---|
| `PawnWire` | What both others share: finding the Play world and player, the adapter registry, actor inspection, state paths, the multiplayer roster, hiding secrets in error text | [WireSource.h](../../PawnWire/Source/PawnWire/Public/WireSource.h), [PlayState.h](../../PawnWire/Source/PawnWire/Public/PlayState.h) |
| `PawnWireBridge` | The pipe, the access menu, commands, plans, traversal, motion, art, on-screen UI, multiplayer driving and checks | [PawnWireModule.cpp](../../PawnWire/Source/PawnWireBridge/Private/PawnWireModule.cpp) |
| `PawnWireRecorder` | Rolling history, manual recording, the clip writer, the toolbar | [WireRecorder.cpp](../../PawnWire/Source/PawnWireRecorder/Private/WireRecorder.cpp) |

The bridge and the recorder do not depend on each other. An install can hold either or both. [PawnWireModule.cpp](../../PawnWire/Source/PawnWire/Private/PawnWireModule.cpp) in the core module checks what is installed and loads both chosen modules before it enables either, so a partial install never opens the pipe. `-PawnWireMode=Recorder|Bridge|Both` chooses at launch, or `Mode=` with one of the three under `[PawnWire]` in `EditorPerProjectUserSettings`. `-PawnWireHistory=Off|Lite|Full` sets the history at launch.

All three modules are editor-only, Win64, and excluded from Shipping.

`install/Stage-Profile.ps1 -Profile Recorder|Bridge|Both -Destination DIR` copies one profile's source, `Stage-Prebuilt.ps1` copies its built files for the same engine build, and `Stage-Reader.ps1` copies the offline clip reader. `Build-TestHost.ps1` adds `tests/native` and stamps the copy `testHost`; never distribute such a copy.

[WireVersions.h](../../PawnWire/Source/PawnWire/Public/WireVersions.h) maps the protocol and data formats to their implementations. [Versioning PawnWire](versioning.md) explains when to change each number and how to check compatibility.

## A live command

1. With live access on, the bridge creates a pipe with a random name and writes its process id, pipe id and a ticket to `%LOCALAPPDATA%\PawnWire\Sessions\PID.json`.
2. The command line reads that file, picks the editor and connects.
3. Each message is a 4-byte length and UTF-8 JSON, at most 64 KiB each way.
4. A worker thread handles the pipe. The game thread takes requests from its queue and is the only thread that touches game objects.
5. A plan is sent once, as a whole. The engine runs it: it acts when the world starts a tick and reads results when the tick ends. The command line collects the receipt.

Each request carries the ticket. The pipe accepts one client, only from the Windows logon session that started Unreal, and no remote client. When the client disconnects, the run ends and held input is released. A repeated request returns the first answer and does not act again. The editor keeps the last 64 answers and refuses a repeat of the 4,096 requests before those. Older numbers are forgotten. See [LocalPipe.cpp](../../PawnWire/Source/PawnWireBridge/Private/LocalPipe.cpp).

Nothing a client sends can turn live access on or raise its level. Only the menu and the launch flags do.

## The command line

| File | Does |
|---|---|
| [pw.py](../../cli/pw.py) | Arguments, plan text, connection, output |
| [scenarios.py](../../cli/scenarios.py), [peers.py](../../cli/peers.py) | Version 1 and version 2 cases |
| [verification.py](../../cli/verification.py) | The one rule that turns a run into PASS, FAIL, INCONCLUSIVE or OBSERVED |
| [clips.py](../../cli/clips.py) | Reads shared clips with Unreal closed |
| [maintenance.py](../../cli/maintenance.py) | Adapter checks and the offline impact report |
| [experiments.py](../../cli/experiments.py), [motion.py](../../cli/motion.py), [evidence.py](../../cli/evidence.py) | Turn higher-level commands into plan steps |

The command line compiles; the engine decides what happens in the game. [WireNeeds.h](../../PawnWire/Source/PawnWireBridge/Private/WireNeeds.h) lists what each operation needs from the game, such as a pawn or a walking Character, and is why a command can be refused by name.

## The recorder

It keeps the chosen window in memory blocks and drops the oldest. A save or a manual recording hands blocks to a writer off the game thread. A clip is readable by the command line only after the user shares it, and the exclusions apply to what it reads. Samplers are in `WireRecorder.cpp`, `WireProbes.cpp` and `WireState.cpp`; storage and limits are in [WireClip.h](../../PawnWire/Source/PawnWireRecorder/Private/WireClip.h).

**After a crash.** The writer appends checksummed blocks and, after them, a record in `journal.bin` that covers them. Only what such a record covers counts as verified. An open handle on the journal marks its owner, so another editor leaves it alone. The files are:

| File | Job |
|---|---|
| [WireJournal.h](../../PawnWire/Source/PawnWireRecorder/Private/WireJournal.h) | The checkpoint format and its replay |
| [WireReservation.h](../../PawnWire/Source/PawnWireRecorder/Private/WireReservation.h) | File access and the 2 GiB and 32 MiB limits, shared by every editor |
| [WireRecovery.h](../../PawnWire/Source/PawnWireRecorder/Private/WireRecovery.h) | Find, check, recover and discard. Publishing happens once, under the normal clip name |
| [WireHistory.h](../../PawnWire/Source/PawnWireRecorder/Private/WireHistory.h) | The optional disk copy of recent history |

The recorder decides about consent and deletion, and the toolbar only reports clicks and Play events. The disk copy is deleted after both `EndPIE` and `ShutdownPIE` of the Play it was made in. A missing error flag is not proof of a normal end.

## Extension points

- [PawnWireAdapter.h](../../PawnWire/Source/PawnWire/Public/PawnWireAdapter.h): a game's facts, events, actions and reports. See [adapters](../adapters.md).
- [PawnWireFixture.h](../../PawnWire/Source/PawnWireBridge/Public/PawnWireFixture.h): a game's own reset and spawn actions for test cases.

## Rules for a change

- Touch game objects only on the game thread. Hold them by weak pointer.
- Never change the game to observe it. Read properties; do not call getters.
- Everything has a limit: rows, bytes, time, handles. Say when a limit cut something off.
- Missing evidence is never a pass.
- Release every input you hold on every way out.
- Test-only code is compiled only in test hosts (`PW_TEST_HOST`).

Live checks share one open editor: see [running playtests](playtests.md).
