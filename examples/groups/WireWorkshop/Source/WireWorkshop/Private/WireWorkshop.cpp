// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "PawnWireAdapter.h"
#include "Workshop.h"
#include "EngineUtils.h"
#include "Components/MeshComponent.h"
#include "Modules/ModuleManager.h"
using namespace PawnWire;
// Every list is the game's own, so a new tool, resource or object shows up without a change here.
static AWorkshop* FindShop(const UWorld& World,bool& bAmbiguous)
{
    AWorkshop* Found=nullptr; bAmbiguous=false;
    for (TActorIterator<AWorkshop> It(&World); It; ++It) { bAmbiguous=Found!=nullptr; Found=*It; }
    return bAmbiguous ? nullptr : Found;
}
static const AWorkshop* TheShop(const UWorld& World) { bool Ambiguous; return FindShop(World,Ambiguous); }
static const FWorkshopObject* ById(const AWorkshop& Shop,const FString& Id)
{
    return Shop.GetObjects().FindByPredicate([&](const FWorkshopObject& Thing){ return Thing.Id==Id; });
}
static FSubject SubjectOf(const UWorld& World,const FString& Id)
{
    FSubject Subject; const AWorkshop* Shop=TheShop(World);
    if (const auto* Thing=Shop ? ById(*Shop,Id) : nullptr) Subject.Actor=Thing->Actor.Get();
    if (Subject.Actor.IsValid()) Subject.Mesh=Subject.Actor->FindComponentByClass<UMeshComponent>();
    return Subject;
}
struct FWord { const TCHAR* Key; FString Value; };
struct FNum { const TCHAR* Key; double Value; };
static TSharedRef<FJsonObject> Fields(std::initializer_list<FWord> Words,std::initializer_list<FNum> Numbers={})
{
    auto Data=MakeShared<FJsonObject>();
    for (const auto& W:Words) Data->SetStringField(W.Key,W.Value);
    for (const auto& N:Numbers) Data->SetNumberField(N.Key,N.Value);
    return Data;
}
// A report returns at most 40 values and 8 rows of a list, so three fields per row and both counts.
template<class T,class F> static FFields ListOf(const TCHAR* Key,const TArray<T>& Items,F Row)
{
    TArray<TSharedPtr<FJsonValue>> Out;
    for (int32 I=0; I<FMath::Min(Items.Num(),8); ++I) Out.Add(Row(Items[I]));
    auto Data=Fields({},{{TEXT("total"),double(Items.Num())}});
    Data->SetBoolField(TEXT("partial"),Items.Num()>8);
    Data->SetArrayField(Key,Out);
    return Data;
}
static TSharedPtr<FJsonValue> Cell(const TSharedRef<FJsonObject>& Data) { return MakeShared<FJsonValueObject>(Data); }
class FWireWorkshop final : public IModuleInterface
{
    FRegistrations Registered;
    static FCapability Fact(const TCHAR* Name,const TCHAR* Meaning,const TCHAR* Schema,FQuery Query)
    {
        FCapability C;
        C.Name=Name; C.Kind=TEXT("fact"); C.Meaning=Meaning; C.Fields=Schema; C.Query=MoveTemp(Query);
        return C;
    }
    // A report of a whole list, which clips keep.
    void AddList(const TCHAR* Name,TFunction<FFields(const AWorkshop&)> Read)
    {
        Registered.AddCaptureReport(Name,
            [Read](const AActor& Actor)->FFields { const auto* Shop=Cast<AWorkshop>(&Actor); return Shop ? Read(*Shop) : FFields(); },
            TEXT("Workshop"),
            [](const UWorld& World,bool& bAmbiguous)->const AActor* { return FindShop(World,bAmbiguous); });
    }
    void StartupModule() override
    {
        auto Player=Fact(TEXT("workshop.player"),TEXT("The player's tool, its phase (ready or empty) and how many uses so far."),
            TEXT("tool:string,phase:string,uses:number"),
            [](UWorld& World,const FFields&)->FFields {
                const AWorkshop* Shop=TheShop(World);
                if (!Shop) return {};
                return Fields({{TEXT("tool"),Shop->GetTool().ToString()},{TEXT("phase"),Shop->GetPhase()}},{{TEXT("uses"),double(Shop->GetUses())}});
            });
        Player.bRecordLocal=true;    // Clips keep it.
        Registered.Add(MoveTemp(Player));
        AddList(TEXT("workshop.resources"),[](const AWorkshop& Shop) {
            return ListOf(TEXT("resources"),Shop.GetResources(),[](const FWorkshopResource& R) {
                return Cell(Fields({{TEXT("name"),R.Name.ToString()},{TEXT("state"),R.State()}},{{TEXT("value"),R.Amount}}));
            });
        });
        auto Resource=Fact(TEXT("workshop.resource"),
            TEXT("One resource by name, in units of the game. state: ok, low or empty. Unavailable for an unknown name."),
            TEXT("name:string,value:number,state:string"),
            [](UWorld& World,const FFields& Args)->FFields {
                const AWorkshop* Shop=TheShop(World);
                if (!Shop) return {};
                const FName Name(*Args->GetStringField(TEXT("name")));
                for (const auto& R:Shop->GetResources()) if (R.Name==Name)
                    return Fields({{TEXT("name"),R.Name.ToString()},{TEXT("state"),R.State()}},{{TEXT("value"),R.Amount}});
                return {};
            });
        Resource.Args=TEXT("name:string"); Registered.Add(MoveTemp(Resource));
        auto Selection=Fact(TEXT("workshop.selection"),
            TEXT("Selected and hovered object ids and kinds, empty for none. The selected object is the live subject."),
            TEXT("selected:string,kind:string,hovered:string,hovered_kind:string"),
            [](UWorld& World,const FFields&)->FFields {
                const AWorkshop* Shop=TheShop(World);
                if (!Shop) return {};
                const auto *Chosen=ById(*Shop,Shop->GetSelected()), *Seen=ById(*Shop,Shop->GetHovered());
                return Fields({{TEXT("selected"),Shop->GetSelected()},{TEXT("kind"),Chosen ? Chosen->Kind.ToString() : FString()},
                    {TEXT("hovered"),Shop->GetHovered()},{TEXT("hovered_kind"),Seen ? Seen->Kind.ToString() : FString()}});
            });
        Selection.bRecordLocal=true;
        Selection.ResolveSubject=[](UWorld& World,const FJsonObject& Sample) { return SubjectOf(World,Sample.GetStringField(TEXT("selected"))); };
        Registered.Add(MoveTemp(Selection));
        AddList(TEXT("workshop.entities"),[](const AWorkshop& Shop) {
            return ListOf(TEXT("entities"),Shop.GetObjects(),[](const FWorkshopObject& Thing) {
                return Cell(Fields({{TEXT("id"),Thing.Id},{TEXT("kind"),Thing.Kind.ToString()},{TEXT("state"),Thing.State()}}));
            });
        });
        const auto ResolveId=[](UWorld& W,const FJsonObject& S) { return SubjectOf(W,S.GetStringField(TEXT("id"))); };
        auto Entity=Fact(TEXT("workshop.entity"),
            TEXT("One object by id. health in units of the game, x y z in cm, speed in cm/s. Unavailable once it is gone."),
            TEXT("id:string,kind:string,state:string,health:number,x:number,y:number,z:number,speed:number"),
            [](UWorld& World,const FFields& Args)->FFields {
                const AWorkshop* Shop=TheShop(World);
                const auto* Thing=Shop ? ById(*Shop,Args->GetStringField(TEXT("id"))) : nullptr;
                const AActor* Actor=Thing ? Thing->Actor.Get() : nullptr;
                if (!Actor) return {};
                const FVector At=Actor->GetActorLocation();
                return Fields({{TEXT("id"),Thing->Id},{TEXT("kind"),Thing->Kind.ToString()},{TEXT("state"),Thing->State()}},
                    {{TEXT("health"),Thing->Health},{TEXT("x"),At.X},{TEXT("y"),At.Y},{TEXT("z"),At.Z},{TEXT("speed"),Thing->Velocity.Size()}});
            });
        Entity.Args=TEXT("id:string"); Entity.ResolveSubject=ResolveId;
        Registered.Add(MoveTemp(Entity));
        auto Nearest=Fact(TEXT("workshop.nearest"),
            TEXT("Nearest object of this kind to the player in cm, even behind walls. Amount is remaining health."),
            TEXT("id:string,kind:string,amount:number,x:number,y:number,z:number,distance:number"),
            [](UWorld& World,const FFields& Args)->FFields {
                const auto* Shop=TheShop(World);
                double Distance=0;
                const auto* Best=Shop ? Shop->Nearest(Args->GetStringField(TEXT("kind")),Distance) : nullptr;
                if (!Best) return {};
                const FVector At=Best->Actor->GetActorLocation();
                return Fields({{TEXT("id"),Best->Id},{TEXT("kind"),Best->Kind.ToString()}},
                    {{TEXT("amount"),Best->Health},{TEXT("x"),At.X},{TEXT("y"),At.Y},{TEXT("z"),At.Z},{TEXT("distance"),Distance}});
            });
        Nearest.Args=TEXT("kind:string"); Nearest.ResolveSubject=ResolveId;
        Registered.Add(MoveTemp(Nearest));
        FCapability Event;
        Event.Name=TEXT("workshop.event"); Event.Kind=TEXT("event");
        Event.Meaning=TEXT("A decision of the game. kind: rejected, destroyed or a tool's effect. target: object id. reason: why rejected.");
        Event.Fields=TEXT("kind:string,tool:string,target:string,reason:string,amount:number");
        Event.Subscribe=[](UWorld& World,FPublish Send)->FDetach {
            bool Ambiguous; AWorkshop* Shop=FindShop(World,Ambiguous);
            if (!Shop) return {};
            const auto Handle=Shop->OnDecision.AddLambda([Send](const FWorkshopDecision& D) {
                Send(Fields({{TEXT("kind"),D.Kind.ToString()},{TEXT("tool"),D.Tool.ToString()},{TEXT("target"),D.Target},
                    {TEXT("reason"),D.Reason.Left(128)}},{{TEXT("amount"),D.Amount}}));
            });
            return [Weak=TWeakObjectPtr<AWorkshop>(Shop),Handle] { if (Weak.IsValid()) Weak->OnDecision.Remove(Handle); };
        };
        Registered.Add(MoveTemp(Event));
        Registered.AddReport(TEXT("workshop.diagnostics"),[](const AActor& Actor)->FFields {
            const auto* Shop=Cast<AWorkshop>(&Actor);
            return Shop ? ListOf(TEXT("lines"),Shop->Report(),[](const FString& Line)->TSharedPtr<FJsonValue> { return MakeShared<FJsonValueString>(Line); }) : FFields();
        },TEXT("Workshop"));
    }
    void ShutdownModule() override { Registered.Reset(); }
};
IMPLEMENT_MODULE(FWireWorkshop,WireWorkshop)
