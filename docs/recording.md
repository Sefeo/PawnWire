# Record a bug

When something goes wrong while you play in the editor, save what just happened as a short clip and hand it to your agent. The agent reads the clip later, with Unreal closed. No agent has to be connected while you play.

A clip is text: inputs, movement, warnings, nearby actors and more. It holds no video and no pictures.

For offline analysis on another Windows PC, install [Reader](install.md#choices). It can inspect shared clips from UE 5.7, 5.8 and 5.9 without Unreal installed. Keep the copy private. Withdrawing access on the recording PC cannot revoke an independent copy.

## Your first clip

You need PawnWire [installed](install.md) with the recorder, in a [matching Unreal Editor](install.md#choosing-an-engine) on Windows.

1. In the editor toolbar next to Play, open **PawnWire** and choose **Full**. History is **Off** until you choose, and the editor remembers your choice.
2. Start Play and reproduce the bug. Click in the game view, then press **F9**. This saves up to the last 30 seconds by default.
3. Open **PawnWire → Saved clips**, select the clip and press **Copy command**. This gives your agent access to that one clip.
4. Paste the command to your agent and say what you saw.

The command looks like this, run from your project's folder. For a clip of a multiplayer match it ends with `--multiplayer`:

```powershell
./Plugins/PawnWire/CLI/pw clip show 12ab34cd56ef7890
```

The agent follows the [clip guide](../skills/pawnwire/references/clips.md), which lists every offline command.

## Choose how much to keep

| Setting | What it keeps | Use it when |
|---|---|---|
| **Off** | Nothing | You do not want any history |
| **Lite** | Gameplay, input actions and diagnostics. Movement is sampled on changes and at intervals | You want history always on |
| **Full** | Lite, plus movement every tick, more state and actor samples, overlaps, later aim samples and, in single-player, material and light changes | You are hunting a bug. In multiplayer, players are sampled as in Lite |
| **Custom** | Your selection of player, world, state and output tracks, plus markers | You want to narrow down the evidence or change detail for one track |

A blue outline marks the applied mode. Open **Custom**, start from Lite or Full, edit the groups and choose **Apply Custom**. Closing without applying discards the draft. Switching mode or applying a changed profile clears unsaved history. Saved clips stay on disk. Physical keys have their own switch. Input protection stays active in every mode.

In **Keep last**, choose a preset or enter 1 to 600 whole seconds and press Enter. Shortening the window discards older history. Increasing it lets new history build up. **Filling** is normal after starting Play. **68 / 300 s kept** with **Memory cap** means only the most recent 68 seconds remain. The 64 MiB capture budget takes priority over the requested time. History older than two seconds is compressed in memory, so it takes a very busy game to fill the budget. In one test, [ten minutes of a busy two-player match](../Benchmarks.md#how-much-of-a-busy-game-can-a-recording-keep) fit with room to spare. Saves which are still being written use the same budget, so they can shorten the window too.

Turn on **Show stats** to see kept seconds, memory budget usage and average sampling time under PawnWire on the editor toolbar, even with the menu closed. With the [disk copy](#keep-a-disk-copy-of-recent-history) on, it also shows how many seconds are on disk and how old the last part is. Hover over the status line for the 95th percentile, storage limit and last successful save. Sampling time covers recorder work only. Amber warns of memory pressure or shortened history. Red flags gaps. **At most** before a drop count means that the losses of a very busy moment were added up in tenths of a second, and the window starts inside one of them. A complete time window can still contain dropped rows.

**Record** and **Stop** make a longer clip. Record uses the applied Custom profile when selected. Otherwise it uses Full detail, even with history Off. It writes to disk as it goes. During a Full manual recording, Lite history keeps its own sampling schedule. Review each clip before sharing. Stopping Play ends it. If Unreal crashes first, you can usually [recover most of it](#after-a-crash).

Other controls in the same menu:

- **Bookmark** marks a moment inside the history or the recording.
- **Tail +3s** keeps recording for up to three seconds after you save. It is off by default.
- **Keys on** also records physical keys, mouse and gamepad, including keys your game does not map. It is off by default. Custom text fields can escape filtering. Turn **Keys** off before typing secrets. Read [Privacy](#privacy-and-storage) first. A key that your game reads directly, without an input action, shows in a clip only with it on.
- Expand **PIE viewport shortcuts** to set the keys. Save is F9. Start, Stop and Bookmark have no key until you set one. Start and Stop may share a key, which then toggles. A key your game or the editor already uses can block a shortcut, and the menu says which.

## After a crash

When Unreal ends before a recording or a save is finished, PawnWire keeps the part that reached the disk. The next time you open the project, the PawnWire menu lists **Check interrupted recordings** with their number. The toolbar button itself does not show it. Nothing is recovered, shared or deleted until you choose.

1. Open the list and press **Check**. It says how far the data is verified and changes nothing.
2. Press **Recover** to turn the verified part into a private clip. The button reads **Finish save** when the whole save had been written.
3. Share the clip as usual, or press **Discard** to delete the recording for good.

**What you get back:** the part up to the last checkpoint, which is normally a few seconds before the end. The clip says that its end is missing. It cannot show the moment of the crash or why it happened.

| At the time of the crash | Recoverable |
|---|---|
| A recording started with **Record** | Yes |
| A save with F9, still being written | The part already written. The list says whether it reaches your key press |
| History that you had not saved | Only with the disk copy below |

### Keep a disk copy of recent history

Tick **Keep a disk copy of recent history** to have the last seconds after a crash even if you never pressed a key. It needs at least 3 seconds of history and is off each time the editor starts. Hover over it for its limits and folder. While history is **Off** the box is grey and nothing is written. It keeps its tick, so the copy starts again when you choose Lite, Full or Custom.

- **What it keeps:** up to the last 30 seconds and 32 MiB, even when **Keep last** is longer. Nothing from before you ticked the box is written.
- **Where:** in the same folder as your clips, [unencrypted](#privacy-and-storage). With **Keys** on, it also holds the physical keys you press. Turning **Keys** on later leaves the disk copy on.
- **When it is deleted:** when Play ends normally, when you untick the box, when you turn history off or keep less than 3 seconds of it, and when you turn on **Every-tick state**. Turning **Keys** off deletes it too and starts a new one without keys. If a file cannot be deleted, PawnWire tries again and the menu says so.
- **When it stays:** after a crash, or when PawnWire cannot tell that Play ended normally. It then waits in the list until you recover or discard it. It never expires there.
- **Loading a level:** the copy of the previous level ages while the next one loads. After a crash more than about 30 seconds into a load, nothing of it is left.

The status line at the top of the menu shows how many seconds are on disk and when the last part was written. **Show stats** puts the same on the toolbar.

## What a clip can answer

| Question | Tracks that help |
|---|---|
| What did the player press, and did the game react? | `keys`, `input`, `actions`, `motion` |
| What did the character touch or stand on? | `contacts`, `objects`, `environment` |
| What appeared, moved or was destroyed nearby? | `actors`, and the movement summaries from `clip motion` |
| Were there warnings, errors or Blueprint exceptions? | `diagnostics` |
| Did a montage or effect start and end? | `anim`, `fx`, `visuals` |
| What was the player looking at? | `aim` |
| What did the game's own systems report? | `adapters`, if the project has [adapters](adapters.md) |
| What did each player see? | `peers`, `peer_input`, see [two or more players](multiplayer.md) |

Repeated hits against the same surface can share a row even when **Objects** is off. Check the count and the time of the last hit.

When two Enhanced Input actions share a name, PawnWire skips their values and keeps recording other actions. The panel shows an example name. Check `action_name_conflicts` in `clip coverage ID` for up to eight skipped names per track, each limited to 64 characters. The `more` flag means the list is incomplete. Shorter lists can appear in `show`, `read` and `summarize`. This does not increase the drop count.

**A missing row proves nothing.** Sampling can miss brief changes, callbacks can be missed and rows can be dropped under load. `clip coverage ID` shows what was excluded, lost or never watched.

The recorder reads a few common property names on things the player touches, such as `bOpen`, `bLocked` and `Health`. For anything else that matters, add an [adapter](adapters.md).

## Draft a test from a shared clip

With Unreal closed, choose up to 30 seconds of a shared clip. Give the draft a new filename outside the clip store. This example selects the first two seconds of a clip at least that long.

```powershell
./pw.cmd clip draft 12ab34cd56ef7890 --from 0 --to 2 --output use.pwdraft.json
```

The draft is private working material. It can contain physical key names and project values. Keep it with the same care as the shared clip. With **Keys** off, look for mapped actions and fill in missing steps yourself. Full recordings with project facts can suggest starting conditions and fields to check.

Review `issues`, the press and release ticks, and the age of each observation. A field sampled before the last press may already have changed again. Decide what the correct outcome should be. For example, if one press spent two charges, the observed value describes the bug. The expected value is left blank.

The draft cannot run or pass. In the full CLI, follow the [case guide](cases.md) to review it. Overlapping presses, such as jumping while running, are drafted as one `inputs` step. Compare its offsets with what you pressed, and remove an accidental press or record the sequence again. Floating-point samples cannot guard input. Pick a stable boolean, exact string or integer with magnitude below 2^53.

A case replays each press for the same number of ticks, so at another frame rate the player moves a different distance. Record at the rate at which the test will run, or cap both with `t.MaxFPS`. The [case guide](cases.md#from-a-recorded-bug-to-a-test) says how a result reports the difference.

## Catch a value that changes for one tick

Some bugs show a wrong value for only a tick or two. Ordinary sampling can miss it.

1. Give the value to PawnWire through a [capture report](adapters.md#record-state-in-clips).
2. Tick **Every-tick state** in the PawnWire menu before you reproduce the bug.
3. Choose **Full** history or press **Record**, then save as usual.

The menu entry then shows `[Tick: armed]` while it waits and `[Tick: active]` once it samples. `[Tick: gaps]` means some ticks were missed. Open **Tick sources and seats** to check fewer things, which costs less.

| You see | Every-tick state helps? |
|---|---|
| A value is wrong at the end of one or two ticks | Yes |
| A value changes and changes back within one tick | No. Record an event from the system that changes it |
| Only the picture is wrong | No. State and rendered frames can differ |

It costs CPU time, can shorten the history and can cause drops. History holds about 250 changed rows a second of a small report, for all reports and players together. Above that, rows are dropped and the clip gives the number ([limits](limits.md#recording)). It stays on across Play runs until you restart the editor. In a clip, `tick` with `through_tick` shows an unbroken run of checks. Without that range, do not assume the value stayed the same in between.

## Privacy and storage

- **Where:** `%LOCALAPPDATA%\PawnWire\Clips`, outside your project. Removing the plugin does not delete clips.
- **Not encrypted.** Any program running as your Windows user can read the files. The blocks of a clip are compressed, which protects nothing. Keep the folder private.
- **Sharing:** PawnWire's `clip` commands open only clips you have shared. **Withdraw** ends access, but cannot take back what was already read. **Remove** deletes a clip for good.
- **Removing is not taking back.** It does not erase what is already in your clipboard history, a terminal or an agent's conversation.
- **The disk copy** of recent history and the remains of an interrupted recording are kept here too. Agents cannot read either until you recover the recording and share the clip.
- **Nothing is uploaded** by PawnWire. A cloud agent that reads a clip does send what it reads to its service.
- **Exclude tracks** before sharing. The box starts with `diagnostics`, because logs can include unrelated text. Clear it to include warnings and errors. The note you type is shared whatever you exclude.
- **Filtering is best effort.** Key capture pauses while the console is active or a [recognized text widget](../SECURITY.md) has focus, or while the editor is not the active application. Custom chat or login fields may be missed. Turn **Keys** off before typing anything secret.
- **Turning Keys off** stops new keys only. Keys already in the history can still be saved.
- Log messages longer than 256 characters are stored as `[redacted]`.
- All clips together can take about 2 GiB.
- Screenshots from live agent sessions are kept elsewhere, in the project's `Saved/PawnWire/Shots`. Removing a clip does not remove them.

See the [security guidance](../SECURITY.md) before sharing a clip and the [license](../LICENSE) for the tool.

If a save fails, the toolbar says why. In a checkout of this repository, [Inspect-ClipStore.ps1](../tools/Inspect-ClipStore.ps1) lists incomplete files to delete by hand.

## Limits

- Record during Play in the Windows editor. Packaged games are excluded.
- In single player, movement and Enhanced Input action values follow the possessed pawn. When comparing samples, stay within one possession. Getting out of a car can change the recorded position instantly. Ground state and specialist Character probes have [limits](limits.md#recording). For vehicle-specific values, use [adapter reports](adapters.md#record-state-in-clips).
- A clip is saved in format 4, and a recovered clip in format 5. Use the matching Reader: PawnWire 1.4 and older refuse format 4, and 1.5 refuses format 5. The current Reader also reads formats 1 to 3.
- A manual recording which reaches the clip's 12,000-block limit, the 2 GiB store or the memory limit, or hits a write error, stops there. The clip keeps what fit and says why. A rolling save which does not fit is refused.
- Multiplayer is recorded only in the editor's own multiplayer Play. See [multiplayer](multiplayer.md).
- A picture of the bug is not kept, and there are no rolling thumbnails. Send a screenshot yourself if the look matters.

**Cost.** Lite history added about 0.1 ms to the average game-thread frame in two quiet runs with two players. A third run, while the PC was in use, added 0.236 ms. Full history in single player took about 0.16 ms of the recorder's own work a frame. A frame at 60 fps lasts 16.7 ms. These are averages from two test scenes at a 30 fps cap. See the [benchmark](../Benchmarks.md#what-does-recording-cost) for the ranges and conditions.
