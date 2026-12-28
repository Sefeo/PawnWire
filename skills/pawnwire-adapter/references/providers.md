# Evidence and integration choices

Trace input, request, validation, acceptance or rejection, preparation, execution, spawned or changed objects, interactions, consequences and teardown. For each stage record its authoritative owner, freshness, possible interruption, identity and exact assertion. Keep damage, contact, decision and presentation separate.

## Prefer the smallest durable integration

For single-player native facts identifying a live object, consider `FCapability::ResolveSubject`. Resolve the verified sample's stable ID in the supplied world. Return a weak actor, its mesh or both. Leave empty for no selection: an actor pointer that was never set or was `Reset` counts as empty, a destroyed one as a bad reference. Keep the stable ID and selection state in the fact itself. Test deselection and stale handles. Keep the callback read-only and rebuild every native companion after a change of the public header. Registration refuses it for multiplayer, event and subscription-only capabilities. The catalog then shows `subject: true`, and `adapter read NAME` returns a separate `subject`: an actor for `object HANDLE`, a mesh for `track --mesh HANDLE`, `none` for no selection, or `unavailable` for a bad reference. Never store such a handle as identity in a case, recording or baseline.

Name fields for the predicate they actually measure. For example, `placement_active` can end while `selected_id` and `tool_mode` persist. Document the subject, sampling window, units and invalidation conditions. Distinguish confirmed absence or false from an unavailable observation using supported validity fields or explicit failure statuses. Preserve existing contracts when adding precision. A breaking change needs a reviewed version and consumer migration.

1. Reuse existing generic discovery, input, geometry, motion, recording and viewport features. Check installed versions against the local bridge documentation.
2. Bind existing game decisions through game-owned delegates. Use typed accessors for state. In a Blueprint-only game, look for engine delegates that its Blueprints already reach, such as `OnTakeAnyDamage` behind `ApplyDamage`. A dynamic delegate needs a `UCLASS` with a `UFUNCTION`, and actors spawned later need `AddOnActorSpawnedHandler`. A single reviewed JSON file in the host's .pawnwire/adapters can alias an existing mapped action or read a supported Blueprint-visible Boolean or numeric field on the pawn, controller, player state, game state or one named pawn component. Use bounded pawn tags for presentation cues. Two complete files: `{"version":1,"name":"demo.jump","kind":"action","mapping":"IA_Jump","meaning":"Request jump through existing action"}` and `{"version":1,"name":"demo.dilation","kind":"fact","scope":"pawn","property":"CustomTimeDilation","type":"number","meaning":"Pawn clock multiplier"}`. The loader, `Source/PawnWire/Private/WireAdapters.cpp` in the plugin's source, shows every accepted key. Where a case only needs the property's value, use its state path and write no file. An alias is for a stable name, units or meaning, or a recording need.
3. For a native provider read `Source/PawnWire/Public/PawnWireAdapter.h` in the plugin's source. It declares the registrations, subscriptions and reports. See [a minimal companion](#a-minimal-companion). A first install with `--example combat` also copies a working one. Prefer FRegistrations with explicit Reset on shutdown and PawnTags for existing pawn cues. Separate validity by system so an ambiguous subject cannot suppress unrelated facts. Implement a removable companion with an Editor target allowlist, Win64 platform filter and Shipping exclusion. An Editor-type module may be absent in -game. Inspect actual loading and registrations.
4. For exploration, `FRegistrations::AddReport` can return bounded structured rows from a reviewed const actor accessor. Review transitive calls for mutations such as FindOrAdd. Never forward arbitrary commands or invoke functions by name. Reports are not typed facts and cannot decide PASS or FAIL; `AddCaptureReport` also keeps one in clips. Prefer a stable game-owned decision or state accessor for regression evidence.
5. For inaccessible decisions, explain the missing evidence. In an authorized disposable copy prefer a tiny editor-guarded game-owned accessor or delegate at the decision site. Preserve existing behavior and supply a reviewed reversible change. Require explicit authorization for original-project hooks. Keep shipped assets and gameplay independent of PawnWire. Otherwise mark the gap.

## Choose what survives in a recording

- Check the installed recorder version. On builds with `FullCapture()`, manual Record uses Full detail even with history Off or Lite. Full Save Last 30s shares the samplers. Keep capture in the shared path and let the recorder handle retention.
- Prefer `PawnTags` or a pawn-scoped JSON tags binding for existing local pawn cues. Full capture records a baseline, observed changes and periodic refreshes. Multiplayer samples identify the local seat and world. A casting tag can show a pose but cannot establish that a hit landed. Sampling can miss short transitions.
- For discrete outcomes, subscribe to an existing authoritative event or add a narrow hook. Verify subscription scope in the installed host. Multiplayer case observers can require explicit arming. Check passive support independently for each role.
- Ordinary query-only facts require explicit reads. Keep expensive or parameterized queries on demand. If a recurring question needs passive evidence, choose a bounded state or event provider and document what it misses.

## Contract and lifecycle

Use unique project.feature names. Distinguish on-demand facts from subscribed facts and individual events. Include game-owned actor, activation and attempt keys where available. Record units, spaces, role, source, resolution and reuse behavior. Never invent correlation or encode large IDs in imprecise floats. Raw names are local to a lifetime. Return unavailable for missing subjects or explicit validity fields for absent data.

`Subscribe` runs only while a case waits for the event or a clip records. A fact about the last event must therefore listen on its own. A permanent listener that never polls is fine.

Keep provider work bounded on the game thread. Use weak references, release subscriptions on world change, unregister before unload, reject stale callbacks and test pooling. No background polling, synchronous rendering work, gameplay mutations or unconstrained dispatch in evidence providers. Use the separate authorized fixture registry for test setup only. Include cleanup, ownership and modification reporting. Prefer ordinary game input for every measured action.

Check actual schema limits. Current v1 supports eight typed fields per signature, 128 characters per string, 1 KiB payloads and a `Meaning` of up to 256 characters. A longer `Meaning` makes the registration fail. The log, `describe` and `doctor` give the reason under `adapter_errors`. Split independent reads and use bounded sampling windows. Never return raw unbounded collections. Count project-specific work including hooks, glue and bindings. If adding another item to the same system would require a provider edit, lay the adapter out by [groups](../SKILL.md#group-by-kind-of-evidence).

## A minimal companion

For a single value. Name it for its [group](../SKILL.md#group-by-kind-of-evidence), and use [the companion with all six](groups.md) for a list or for more groups.

Three files under `Plugins/MyGameWire/`. Keep the module `Runtime` and limited to editor targets: an `Editor` module is not loaded in `-game`.

`MyGameWire.uplugin`

```json
{"FileVersion":3,"Version":1,"VersionName":"1","FriendlyName":"MyGame PawnWire adapter",
 "Plugins":[{"Name":"PawnWire","Enabled":true,"TargetAllowList":["Editor"]}],
 "Modules":[{"Name":"MyGameWire","Type":"Runtime","LoadingPhase":"PostEngineInit",
   "TargetAllowList":["Editor"],"PlatformAllowList":["Win64"],"TargetConfigurationDenyList":["Shipping"]}]}
```

`Source/MyGameWire/MyGameWire.Build.cs`

```csharp
using UnrealBuildTool;
public class MyGameWire : ModuleRules
{
    public MyGameWire(ReadOnlyTargetRules target) : base(target)
    {
        PrivateDependencyModuleNames.AddRange(new[]{"Core","CoreUObject","Engine","Json","PawnWire"});
    }
}
```

`Source/MyGameWire/Private/MyGameWire.cpp`

```cpp
#include "PawnWireAdapter.h"
#include "Engine/World.h"
#include "GameFramework/Pawn.h"
#include "GameFramework/PlayerController.h"
#include "Modules/ModuleManager.h"

class FMyGameWire final : public IModuleInterface
{
    PawnWire::FRegistrations Registered;
    void StartupModule() override
    {
        PawnWire::FCapability Fact;
        Fact.Name = TEXT("mygame.player");
        Fact.Kind = TEXT("fact");
        Fact.Meaning = TEXT("The player. type: class of the controlled pawn.");
        Fact.Fields = TEXT("type:string");
        Fact.Query = [](UWorld& World, const PawnWire::FFields&) -> PawnWire::FFields
        {
            const APlayerController* Player = World.GetFirstPlayerController();
            const APawn* Pawn = Player ? Player->GetPawn() : nullptr;
            if (!Pawn) return {};
            auto Data = MakeShared<FJsonObject>();
            Data->SetStringField(TEXT("type"), Pawn->GetClass()->GetName().Left(128));
            return Data;
        };
        Registered.Add(MoveTemp(Fact));
    }
    void ShutdownModule() override { Registered.Reset(); }
};
IMPLEMENT_MODULE(FMyGameWire, MyGameWire)
```

List the plugin in the `.uproject` if the project does not enable its plugins by default.
