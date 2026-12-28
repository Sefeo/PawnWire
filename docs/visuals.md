# Check what you see

Your agent can check how something looks and moves: whether an effect played, when and where, whether a material changed, which animation ran, and how a hand or attachment moved. It gets these from the running game as short text, and takes a screenshot only when the look itself matters.

**Use the timeline to learn what ran and when. Use a picture to judge the result.** They answer different questions. A screenshot cannot tell that an animation was cut off, and a timeline cannot tell whether an effect is readable.

You need [live control](playing.md) with a walking Character in single-player Play. Screenshots need their own permission.

## A first check

Ask your agent: "does the slam effect fire when I press E, and at the right size?" It runs a plan like this, and reads the timeline that comes back:

```powershell
./Plugins/PawnWire/CLI/pw plan --art --delta off "key E; wait 1"
```

The syntax for everything below is in the [art questions guide](../skills/pawnwire/references/art.md).

## What it can check

| Question | What PawnWire reports |
|---|---|
| Which animation ran, and was it interrupted? | Montage starts and endings of the player, credited to the cast that started them |
| Did the effect play, and when? | Effects turning on and off, with their scale, offset and visibility at that moment. Effects that did not exist when the plan started are timed too |
| Whose effect is it? | A search by name across the level, and one other actor's effects on the same timeline |
| Did the material change? | Named material values before and after, and a change that was over before the end |
| Is the hand or weapon where it should be? | Up to four bones or sockets through the movement, and the distance of an attached effect |
| Do two takes differ? | A comparison of two saved pose or picture results |
| What did it look like? | A screenshot at an event, or up to four frames on one sheet, cropped around the player |

Waits can stop a plan until an effect or a montage happens, so that a screenshot lands at the right moment instead of after a guessed delay.

## What it cannot tell you

- **Activation is not visible light.** An effect that is active may be hidden behind something, too small or off screen. Look at a picture.
- **A missing event is not proof.** Check the `coverage` line. When there are more effects than the timeline follows, it says so.
- **Meshes are not effects.** A wall or a sheet of flame made of a mesh is not on the effect timeline.
- **Very short things are missed.** An effect or flash that starts and ends inside one tick, or during one long frame, is not seen.
- **No claim about who caused it.** An effect that is not on the watched actor is marked as not attributed, with its distance.
- **Materials:** no texture pixels, shaders, material parameter collections or layer overrides are read. A texture can change while its name stays the same.
- **`--crop auto` can cut off an effect.** This is a known failed check. Use it together with `--context`, which also keeps the whole frame.
- **Cropping saves what the model reads,** not the engine's work. The full pictures stay on disk and are no more private.
- **Without a renderer** (`-nullrhi`), effects never activate, so a healthy effect looks as if it never fired. The reply says so.

What was never tried is in [limits](limits.md#visual-checks).

## Cost

In one test scene, `--art` added 0.02 ms to the game thread at p95. A later run showed 0.29 ms more while idle frames alone varied by 2.6 ms, and 16 alternating pairs gave a median difference of −0.02 ms. One screenshot costs one long frame, a median of 73 ms, so do not measure timing in a plan that takes a picture. These are one machine and one scene. See the [test record](validation.md#visual-observations).

How these observations compare with stock Unreal MCP in tokens is in [Benchmarks](../Benchmarks.md), with the conditions of each row.
