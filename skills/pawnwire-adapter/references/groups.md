# A companion with the six groups

A complete editor-only plugin under `Plugins/MyGameWire/`. It builds as printed and then answers nothing, because `GameSide.h` is empty. To use it:

1. Replace `mygame` with the project's prefix in the names and `MyGameWire` in the file and class names.
2. Fill `GameSide.h` from the game's code. It is the only file that knows the game.
3. Delete the groups that the game does not have, or that `inspect` and `state` already read: the registration and its reader.

The [rules for groups](../SKILL.md#group-by-kind-of-evidence) apply. Above all, each reader copies a list that the game owns, so a new tool, resource or object kind needs no change here. A `Meaning` describes its group and never lists the items: it is part of the saved baseline, so a list would make each new item count as a change.

## Files

`MyGameWire.uplugin`. If the game's code is a plugin, add that plugin to `Plugins`, with the same editor limit, so that a packaged game gets no descriptor from this adapter.

```json
{"FileVersion":3,"Version":1,"VersionName":"1","FriendlyName":"MyGame PawnWire adapter",
 "Plugins":[{"Name":"PawnWire","Enabled":true,"TargetAllowList":["Editor"]}],
 "Modules":[{"Name":"MyGameWire","Type":"Runtime","LoadingPhase":"PostEngineInit",
   "TargetAllowList":["Editor"],"PlatformAllowList":["Win64"],"TargetConfigurationDenyList":["Shipping"]}]}
```

`Source/MyGameWire/MyGameWire.Build.cs`. Add the module that holds the game's code.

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

`Source/MyGameWire/Private/GameSide.h`

```cpp
#pragma once
#include "CoreMinimal.h"
#include "PawnWireAdapter.h"
#include "Engine/World.h"
#include "GameFramework/Actor.h"

// The only file that knows the game. Include its headers and replace the bodies.
// Read lists that the game owns. Never name a tool, resource or object kind.
namespace GameSide
{
struct FPlayer { FString Tool, Phase; };
struct FResource { FString Name, State; double Value=0, Max=0; };
struct FSelection { FString Selected, Hovered; };    // Object ids, empty for none.
struct FEntity
{
    FString Id, Kind, State;
    double Health=0, Speed=0;
    FVector Position=FVector::ZeroVector;
    TWeakObjectPtr<AActor> Actor;    // Leave empty for an object without one.
};
struct FEvent { FString Kind, Tool, Target, Reason; double Amount=0; };

// The one actor that holds the state, in the given world only. Null when there is none, and
// bAmbiguous when there are several. State in a subsystem: return the game state and read by its world.
inline AActor* FindOwner(const UWorld& World,bool& bAmbiguous) { bAmbiguous=false; return nullptr; }
inline bool ReadPlayer(const AActor& Holder,FPlayer& Out) { return false; }
inline TArray<FResource> ReadResources(const AActor& Holder) { return {}; }
inline bool ReadSelection(const AActor& Holder,FSelection& Out) { return false; }
inline TArray<FEntity> ReadEntities(const AActor& Holder) { return {}; }
// Bind the game's decision delegate and pass each decision on. Return how to unbind it, holding
// the owner weakly, or an empty function when there is nothing to bind.
inline PawnWire::FDetach Listen(AActor& Holder,TFunction<void(const FEvent&)> Send) { return {}; }
// Text from the game's own const report functions, one line each.
inline TArray<FString> ReadDiagnostics(const AActor& Holder) { return {}; }
}
```

`Source/MyGameWire/Private/MyGameWire.cpp`

```cpp
#include "GameSide.h"
#include "Modules/ModuleManager.h"

using namespace PawnWire;

namespace
{
constexpr int32 RowLimit=8;    // A report returns at most eight rows of a list.

const AActor* Holder(const UWorld& World)
{
    bool bAmbiguous=false;
    const AActor* Actor=GameSide::FindOwner(World,bAmbiguous);
    return bAmbiguous ? nullptr : Actor;
}

GameSide::FEntity EntityById(const AActor& Actor,const FString& Id)
{
    for (const auto& Entity:GameSide::ReadEntities(Actor)) if (Entity.Id==Id) return Entity;
    return {};
}

// {"total": N, "partial": bool, KEY: [rows]}. Keep rows at three fields: a report returns at most 40 values.
template<class T,class F> FFields ListOf(const TCHAR* Key,const TArray<T>& Items,F Fill)
{
    TArray<TSharedPtr<FJsonValue>> Out;
    for (int32 I=0; I<FMath::Min(Items.Num(),RowLimit); ++I)
    {
        auto Row=MakeShared<FJsonObject>();
        Fill(Items[I],*Row);
        Out.Add(MakeShared<FJsonValueObject>(Row));
    }
    auto Data=MakeShared<FJsonObject>();
    Data->SetNumberField(TEXT("total"),Items.Num());
    Data->SetBoolField(TEXT("partial"),Items.Num()>RowLimit);
    Data->SetArrayField(Key,Out);
    return Data;
}

FCapability Fact(const TCHAR* Name,const TCHAR* Meaning,const TCHAR* Fields)
{
    FCapability C;
    C.Name=Name; C.Kind=TEXT("fact"); C.Meaning=Meaning; C.Fields=Fields;
    return C;
}
}

class FMyGameWire final : public IModuleInterface
{
    FRegistrations Registered;

    // A list report that clips keep. Only the owner of the state answers it.
    void AddList(const TCHAR* Name,TFunction<FFields(const AActor&)> Read)
    {
        Registered.AddCaptureReport(Name,
            [Read](const AActor& Actor)->FFields { return &Actor==Holder(*Actor.GetWorld()) ? Read(Actor) : FFields(); },
            TEXT(""),    // The owner's class name, such as MyGameState, helps an agent find it.
            [](const UWorld& World,bool& bAmbiguous)->const AActor* { return GameSide::FindOwner(World,bAmbiguous); });
    }

    void StartupModule() override
    {
        // player: what the player is using and doing.
        auto Player=Fact(TEXT("mygame.player"),
            TEXT("What the player is using and doing now. tool: the active tool, power or mode. phase: its state."),
            TEXT("tool:string,phase:string"));
        Player.bRecordLocal=true;    // Clips keep it. Only a fact without arguments can.
        Player.Query=[](UWorld& World,const FFields&)->FFields {
            const AActor* Actor=Holder(World);
            GameSide::FPlayer Value;
            if (!Actor || !GameSide::ReadPlayer(*Actor,Value)) return {};    // Unavailable, not empty.
            auto Data=MakeShared<FJsonObject>();
            Data->SetStringField(TEXT("tool"),Value.Tool);
            Data->SetStringField(TEXT("phase"),Value.Phase);
            return Data;
        };
        Registered.Add(MoveTemp(Player));

        // resources: every resource in one report, and one by name for case checks.
        AddList(TEXT("mygame.resources"),[](const AActor& Actor) {
            return ListOf(TEXT("resources"),GameSide::ReadResources(Actor),[](const GameSide::FResource& R,FJsonObject& Row) {
                Row.SetStringField(TEXT("name"),R.Name);
                Row.SetNumberField(TEXT("value"),R.Value);
                Row.SetStringField(TEXT("state"),R.State);
            });
        });
        auto Resource=Fact(TEXT("mygame.resource"),
            TEXT("One resource by name, in the game's units. state: the game's own word. Unavailable for an unknown name."),
            TEXT("name:string,value:number,max:number,state:string"));
        Resource.Args=TEXT("name:string");
        Resource.Query=[](UWorld& World,const FFields& Args)->FFields {
            const AActor* Actor=Holder(World);
            if (!Actor) return {};
            const FString Name=Args->GetStringField(TEXT("name"));
            for (const auto& R:GameSide::ReadResources(*Actor)) if (R.Name==Name)
            {
                auto Data=MakeShared<FJsonObject>();
                Data->SetStringField(TEXT("name"),R.Name);
                Data->SetNumberField(TEXT("value"),R.Value);
                Data->SetNumberField(TEXT("max"),R.Max);
                Data->SetStringField(TEXT("state"),R.State);
                return Data;
            }
            return {};
        };
        Registered.Add(MoveTemp(Resource));

        // selection: what is selected and hovered, with the selected actor as the live subject.
        auto Selection=Fact(TEXT("mygame.selection"),
            TEXT("Selected and hovered object ids and kinds, empty for none. The selected object is the live subject."),
            TEXT("selected:string,kind:string,hovered:string,hovered_kind:string"));
        Selection.bRecordLocal=true;
        Selection.Query=[](UWorld& World,const FFields&)->FFields {
            const AActor* Actor=Holder(World);
            GameSide::FSelection Value;
            if (!Actor || !GameSide::ReadSelection(*Actor,Value)) return {};
            auto Data=MakeShared<FJsonObject>();
            Data->SetStringField(TEXT("selected"),Value.Selected);
            Data->SetStringField(TEXT("kind"),EntityById(*Actor,Value.Selected).Kind);
            Data->SetStringField(TEXT("hovered"),Value.Hovered);
            Data->SetStringField(TEXT("hovered_kind"),EntityById(*Actor,Value.Hovered).Kind);
            return Data;
        };
        Selection.ResolveSubject=[](UWorld& World,const FJsonObject& Sample) {
            FSubject Subject;    // Empty means no selection.
            const AActor* Actor=Holder(World);
            if (Actor) Subject.Actor=EntityById(*Actor,Sample.GetStringField(TEXT("selected"))).Actor;
            return Subject;
        };
        Registered.Add(MoveTemp(Selection));

        // entities: every active object in one report, and one by id with its details.
        AddList(TEXT("mygame.entities"),[](const AActor& Actor) {
            return ListOf(TEXT("entities"),GameSide::ReadEntities(Actor),[](const GameSide::FEntity& E,FJsonObject& Row) {
                Row.SetStringField(TEXT("id"),E.Id);    // A string: large numbers lose digits.
                Row.SetStringField(TEXT("kind"),E.Kind);
                Row.SetStringField(TEXT("state"),E.State);
            });
        });
        auto Entity=Fact(TEXT("mygame.entity"),
            TEXT("One object by id. health in the game's units, x y z in cm, speed in cm/s. Unavailable once it is gone."),
            TEXT("id:string,kind:string,state:string,health:number,x:number,y:number,z:number,speed:number"));
        Entity.Args=TEXT("id:string");
        Entity.Query=[](UWorld& World,const FFields& Args)->FFields {
            const AActor* Actor=Holder(World);
            if (!Actor) return {};
            const auto E=EntityById(*Actor,Args->GetStringField(TEXT("id")));
            if (E.Id.IsEmpty()) return {};
            auto Data=MakeShared<FJsonObject>();
            Data->SetStringField(TEXT("id"),E.Id);
            Data->SetStringField(TEXT("kind"),E.Kind);
            Data->SetStringField(TEXT("state"),E.State);
            Data->SetNumberField(TEXT("health"),E.Health);
            Data->SetNumberField(TEXT("x"),E.Position.X);
            Data->SetNumberField(TEXT("y"),E.Position.Y);
            Data->SetNumberField(TEXT("z"),E.Position.Z);
            Data->SetNumberField(TEXT("speed"),E.Speed);
            return Data;
        };
        Entity.ResolveSubject=[](UWorld& World,const FJsonObject& Sample) {
            FSubject Subject;    // Arguments are not passed here, so resolve by the id in the sample.
            const AActor* Actor=Holder(World);
            if (Actor) Subject.Actor=EntityById(*Actor,Sample.GetStringField(TEXT("id"))).Actor;
            return Subject;
        };
        Registered.Add(MoveTemp(Entity));

        // events: every decision and result through one event.
        FCapability Event;
        Event.Name=TEXT("mygame.event");
        Event.Kind=TEXT("event");
        Event.Meaning=TEXT("A decision or result of the game. kind: what happened, in the game's word. target: object id. reason: why rejected.");
        Event.Fields=TEXT("kind:string,tool:string,target:string,reason:string,amount:number");
        Event.Subscribe=[](UWorld& World,FPublish Send)->FDetach {
            bool bAmbiguous=false;
            AActor* Actor=GameSide::FindOwner(World,bAmbiguous);
            if (!Actor || bAmbiguous) return {};
            return GameSide::Listen(*Actor,[Send](const GameSide::FEvent& E) {
                auto Data=MakeShared<FJsonObject>();
                Data->SetStringField(TEXT("kind"),E.Kind);
                Data->SetStringField(TEXT("tool"),E.Tool);
                Data->SetStringField(TEXT("target"),E.Target);
                Data->SetStringField(TEXT("reason"),E.Reason.Left(128));    // A field holds 128 characters.
                Data->SetNumberField(TEXT("amount"),E.Amount);
                Send(Data);
            });
        };
        Registered.Add(MoveTemp(Event));

        // diagnostics: the game's own report text, live only.
        Registered.AddReport(TEXT("mygame.diagnostics"),[](const AActor& Actor)->FFields {
            if (&Actor!=Holder(*Actor.GetWorld())) return {};
            const auto Lines=GameSide::ReadDiagnostics(Actor);
            TArray<TSharedPtr<FJsonValue>> Out;
            for (int32 I=0; I<FMath::Min(Lines.Num(),RowLimit); ++I) Out.Add(MakeShared<FJsonValueString>(Lines[I]));
            auto Data=MakeShared<FJsonObject>();
            Data->SetNumberField(TEXT("total"),Lines.Num());
            Data->SetBoolField(TEXT("partial"),Lines.Num()>RowLimit);
            Data->SetArrayField(TEXT("lines"),Out);
            return Data;
        });
    }
    void ShutdownModule() override { Registered.Reset(); }
};
IMPLEMENT_MODULE(FMyGameWire, MyGameWire)
```

List the plugin in the `.uproject` if the project does not enable its plugins by default.

## Reaching the game's code

- The companion calls the game's module, so name that module in `Build.cs`, and the game's plugin in the `.uplugin` when the code is one.
- Another module can read public members and inline functions. A function or class without the module's `_API` macro does not link. Adding the macro, a const getter or a delegate changes the game: propose it and wait.
- PawnWire calls `Subscribe` once for each world and pawn, so if the owner can appear later during a recording, `Event.Subscribe` must also wait for it with `World.AddOnActorSpawnedHandler` and remove that handler when it detaches.
- Keep every reader strictly read-only: no getter that creates, loads or caches something.
- A game with no list of its tools, resources or objects needs the [rule for that case](../SKILL.md#group-by-kind-of-evidence).

## Optional nearest object

For discovery, register another entity fact `mygame.nearest` with argument `kind:string` and fields `id:string,kind:string,amount:number,x:number,y:number,z:number,distance:number`. State what amount means and use cm for distance and position. Query the game’s own list including resting objects, filter by kind, skip invalid items and minimize distance from the player. Return unavailable without a player or match. Use a stable tie break. Reuse the entity subject resolver. Adding a new kind to the game should require no adapter change.

Ask with `adapter read mygame.nearest kind=pickup`. Use `aim --at X,Y,Z` for the point. This can disclose hidden objects. Distance alone establishes neither visibility nor eligibility. Check selection before acting.

## Read and check each group

```powershell
./pw.cmd --pid N adapter read mygame.player
```
```powershell
./pw.cmd --pid N adapter read mygame.resource name=fuel
```
```powershell
./pw.cmd --pid N nearby --class MyGameState
```
```powershell
./pw.cmd --pid N inspect HANDLE --report mygame.resources
```

`inspect HANDLE --report` asks the owner actor, which `nearby` finds by its class. In a case, `bind before mygame.resource name=fuel` keeps a value and `adapter wait mygame.event kind=hit` waits for an event. A report cannot decide PASS or FAIL.

Then check the shape: add one item to the game's lists, rebuild, and read it through every group without touching the companion.
