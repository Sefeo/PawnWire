# Mesh editing and reversible experiments

**Frozen.** `explore`, `experiment` and mesh editing stay available but are unproven: all three recorded cold runs ended PARTIAL. To turn the camera to a mesh, frame it or drag on it, which is not frozen, use [Aim, frame and drag](aiming.md).

A mesh edit runs in this order:

1. Observe the creating input with `key KEY --observe`. Inspect `visuals --new` or `find --screen-center --changed`.
2. Verify the settled target, [bind it](aiming.md#keep-a-mesh-bound), then use the returned watch ID in `shape WATCH` to record what to preserve.
3. Try one small `gesture --watch WATCH --hold KEY --drag=-2,0,8`. Deltas repeat **per tick**. Check `--pitch-sign` (default `-1`, inverted `1`).
4. Verify a known single undo restores the measured baseline and mode. Stop if the effect or recovery is uncertain.
5. On a reversible target, use `explore --watch WATCH --hold KEY --undo UNDO_KEY --max-trials 4`. Choose anchors and directions for the regions of interest.
6. Refine with measured gestures. Compare each required property and region against the best result with `shape WATCH` before capturing and inspecting the final view.

Use a verified single-player session with `capabilities.experiments`. Examples omit `./pw.cmd --pid PID --world TOKEN` unless shown in full. Substitute live action names, keys and handles.

## Choose a baseline

Choose the properties to improve and those to preserve. Measure them in the same reference before and after each candidate. Compare affected regions independently. One aggregate can hide a local regression.

| Evidence | Interpretation |
|---|---|
| Bounds | Size and position. Require vertex samples for a silhouette. |
| `shape WATCH --silhouette` or `--fine` | Sampled envelopes at 24 × 10 or 48 × 20. Check axis, stride and missing bins. `await stable` checks quiet bounds only. |
| Reference and screen | Watch axes stay fixed from binding. Standalone `shape WATCH --reference reset` uses the current view, and `--reference object` follows component rotation. Establish a fresh baseline after changing reference. Screen bounds remain live. |
| Contour | Check `contour_quality` and `contour_cell_cm` before using regions, holes, cap widths or opening angles. Missing estimates are unknown. Projection cannot establish visibility or material appearance. |
| Local measurements | `tip0` and `tip1` measure thickness in cm at opposite envelope bins. Check orientation. Angles and cap widths are separate estimates. With full coverage, `asymmetry` equals `1 - symmetry`. |

## Compare reversible inputs

First make one small authorized edit and verify that a known single undo restores the measured baseline and the mode. Stop on uncertainty, drift, target loss or failed recovery. A matching sample cannot prove hidden game state or undo history.

**Unknown control.** With `capabilities.reference_shape`, `explore --watch WATCH --hold KEY --undo UNDO_KEY` measures up to 12 edits without captures. It tests signed horizontal and vertical directions at occupied, left and right. Directions run in order at each anchor. For a small budget, choose the anchors and directions explicitly.

~~~powershell
explore --watch WATCH --hold KEY --undo UNDO_KEY --anchors left,right --directions right,up --max-trials 4
~~~

For normalized points use `--anchors "0.25,0.5;0.75,0.5"`. The camera may finish aimed at the last anchor. Read the response table for effects and repeatable gestures, or use `--json` for full evidence. Test modes separately and vary one factor at a time.

**Known candidates.** Use `experiment --watch WATCH --hold KEY --undo UNDO_KEY --gestures right,up --magnitude 30 --ticks 15`. For a custom sequence, repeat `--trial`. Each trial must undo in one action.

- Compare successive modes with `--cycle MODE_KEY --modes 2`. The last mode stays selected. Large matrices can require multiple batches.
- Filter with repeated `--require` expressions or `--target-range height=10..60`. Choose thresholds from the actual task. Omit ranking options to compare without replay.
- **Ranking applies another edit.** In one mode, `--maximize width` (alias `--keep-best width`), `--minimize roughness` or `--weight width=2 --weight roughness=-1` replays the highest-ranked eligible trial after verified recovery. The original baseline is outside the ranking. Check the kept result against it.

**If a trial stops.** Both workflows sample idle motion for 0.3 s by default. Override the 3 cm fallback separately with `--ambient-tolerance`, `--edit-tolerance` and `--undo-tolerance`. Before undo, world motion must exceed the edit threshold and twice sampled idle drift. On `uncertain_effect`, PawnWire retains prior observations and skips undo. Recheck `shape WATCH` and the active mode. Use `--continue-noop` only for exploration where exactly unchanged samples guarantee unchanged gameplay and undo history.

## Batch verified steps

Use an explicit shape check for a known precondition. A shape branch tests the last explicit measurement. Branches cannot nest.

~~~powershell
./pw.cmd --pid PID --world TOKEN plan --watch WATCH 'shape --check width>40; gesture --hold KEY --drag=2,0,5; if world_change>3; shape --fine; else; read hud; end'
~~~

Use `shape --mark A` and `shape --compare A` around custom steps. Guards include width, height, mid, bow, aspect, bow_ratio, concavity, symmetry, roughness, taper, fill, dw, dh, db, change and world_change. Include only known steps before a decision.

## Capture the result

See [framing](aiming.md#frame-a-picture). Use [existing captures](playtest.md#read-hud-text-with-the-fewest-frames) for visual comparison. For new evidence, `plan --sheet 2x2` needs explicit labeled shot steps. `experiment --sheet 2x2` adds a shot per trial, so keep directions × modes at four or fewer. Add `--ocr` to read trial labels from those same frames.
