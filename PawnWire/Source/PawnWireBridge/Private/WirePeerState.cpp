// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "WirePeers.h"
#include "Components/ActorComponent.h"
#include "Engine/Level.h"
#include "Engine/PackageMapClient.h"
#include "Engine/World.h"
#include "EngineUtils.h"
#include "GameFramework/GameModeBase.h"
#include "GameFramework/GameStateBase.h"
#include "GameFramework/PlayerController.h"
#include "GameFramework/PlayerState.h"
#include "HAL/IConsoleManager.h"
#include "UObject/CoreNet.h"
#include "UObject/UnrealType.h"

// Reading, waiting on and comparing the game's state on every machine of a multiplayer session.
// Everything is read between ticks, so a value reported at a time was first seen then, not first set.
namespace PawnWire
{
namespace
{
using ESubject=FPeers::FPeerPath::ESubject;

bool Same(const FStateValue& A,const FStateValue& B)
{
    if(!A.Available() || !B.Available()) return A.Reason==B.Reason;
    if(A.Type!=B.Type) return false;
    if(A.Type==EStateType::Bool) return A.Bool==B.Bool;
    if(A.Type==EStateType::Integer) return A.Number==B.Number;
    if(A.Type==EStateType::Number)
        return FMath::Abs(A.Number-B.Number)<=FMath::Max(1e-4,FMath::Abs(B.Number)*1e-6);
    return A.Text.Equals(B.Text,ESearchCase::CaseSensitive);
}

// Why a value is missing when the thing that would hold it is not there.
bool Absence(const FString& Reason)
{
    for(const auto* Word:{TEXT("not_present"),TEXT("not_found"),TEXT("requires_pawn"),TEXT("null_object"),
        TEXT("gone"),TEXT("component_not_present")})
        if(Reason==Word) return true;
    return false;
}

APlayerState* ServerState(FRoster::FNode& Server,const FRoster::FNode& Owner)
{
    const APlayerState* Known=Owner.State.Get();
    auto* State=Server.World.IsValid() ? Server.World->GetGameState() : nullptr;
    if(!Known || !State) return nullptr;
    for(APlayerState* PS:State->PlayerArray) if(PS && PS->GetPlayerId()==Known->GetPlayerId()) return PS;
    return nullptr;
}

UActorComponent* Named(AActor* Actor,const FString& Name)
{
    for(UActorComponent* C:Actor->GetComponents()) if(IsValid(C) && C->GetName()==Name) return C;
    return nullptr;
}

bool Alive(const UObject* Object)
{
    const auto* Actor=Cast<AActor>(Object);
    return IsValid(Object) && !(Actor && Actor->IsActorBeingDestroyed());
}

// What a class registers for replication. The class default object is asked once for each layout of
// the class, never a live object.
const FLifetimeProperty* Lifetime(UClass* Class,const FProperty* Property)
{
    static TMap<TWeakObjectPtr<UClass>,TPair<int32,TArray<FLifetimeProperty>>> Known;
#if WITH_EDITORONLY_DATA
    const int32 Layout=Class->FieldPathSerialNumber;
#else
    const int32 Layout=0;
#endif
    auto* Entry=Known.Find(Class);
    if(!Entry || Entry->Key!=Layout)
    {
        Class->SetUpRuntimeReplicationData();
        TArray<FLifetimeProperty> List;
        Class->GetDefaultObject()->GetLifetimeReplicatedProps(List);
        Entry=&Known.Add(Class,{Layout,MoveTemp(List)});
    }
    return Entry->Value.FindByPredicate([&](const FLifetimeProperty& L){
        return L.RepIndex>=Property->RepIndex && L.RepIndex<Property->RepIndex+Property->ArrayDim; });
}

bool PushModel()
{
    const auto* Variable=IConsoleManager::Get().FindConsoleVariable(TEXT("Net.IsPushModelEnabled"));
    return Variable && Variable->GetBool();
}

void Merge(const FObject& From,const FObject& Into)
{
    for(const auto& Pair:From->Values) Into->Values.Add(Pair.Key,Pair.Value);
}
}

// The same object on another machine: by the network identity the server gave it, or, for an actor that was
// loaded with a level, by its name in that level.
UObject* FPeers::Counterpart(FNode& Server,FNode& View,UObject* Object)
{
    if(!Object || !View.World.IsValid()) return nullptr;
    if(Server.World==View.World) return Object;
    if(Server.Driver.IsValid() && View.Driver.IsValid())
        if(UObject* Found=SameObject(Server.Driver.Get(),Object,View.Driver.Get(),View.World.Get())) return Found;
    const auto* Actor=Cast<AActor>(Object);
    if(!Actor || !Actor->IsNameStableForNetworking() || !Actor->GetLevel()) return nullptr;
    const FString Wanted=UWorld::RemovePIEPrefix(Actor->GetLevel()->GetPackage()->GetName());
    for(ULevel* Level:View.World->GetLevels())
    {
        if(!Level || UWorld::RemovePIEPrefix(Level->GetPackage()->GetName())!=Wanted) continue;
        UObject* Found=StaticFindObjectFast(nullptr,Level,Actor->GetFName());
        return Found && Found->GetClass()==Actor->GetClass() ? Found : nullptr;
    }
    return nullptr;
}

UActorComponent* FPeers::ViewPart(FNode& View,UObject* Mine,UObject* Theirs,const FString& Name,bool& Missing)
{
    Missing=true;
    auto* Actor=Cast<AActor>(Mine);
    if(!Actor) return nullptr;
    auto* Source=Cast<AActor>(Theirs);
    UActorComponent* Server=Source ? Named(Source,Name) : nullptr;
    if(auto* Node=Find(TEXT("@s")); Node && Server)
    {
        if(auto* Found=Cast<UActorComponent>(Counterpart(*Node,View,Server)); Found && Found->GetOwner()==Actor)
        {
            Missing=false;
            return Found;
        }
        // A component added while the game ran has a name of its own on each machine.
        if(!Server->IsNameStableForNetworking()) return nullptr;
    }
    UActorComponent* Found=Named(Actor,Name);
    Missing=!Found;
    return Found;
}

FString FPeers::ParsePath(const FString& Text,const FString& Default,FPeerPath& Out)
{
    Out.Machine=Default;
    Out.Rest=Text;
    if(Text.StartsWith(TEXT("@")) && !Text.Split(TEXT("/"),&Out.Machine,&Out.Rest)) return TEXT("invalid_path");
    if(!Find(Out.Machine)) return TEXT("unknown_peer");
    if(const FString Why=Out.Parsed.Parse(Out.Rest); !Why.IsEmpty()) return Why;
    const FString& Subject=Out.Parsed.SubjectText();
    if(Subject==TEXT("gs")) Out.Subject=ESubject::GameState;
    else if(Subject==TEXT("gm")) Out.Subject=ESubject::GameMode;
    else if(Subject.StartsWith(TEXT("actor("))) Out.Subject=ESubject::Actor;
    else if(Subject.StartsWith(TEXT("pawn(")) && Subject.EndsWith(TEXT(")")))
    {
        Out.Subject=ESubject::Pawn;
        Out.Seat=Subject.Mid(5,Subject.Len()-6);
    }
    else if(Subject.StartsWith(TEXT("ps(")) && Subject.EndsWith(TEXT(")")))
    {
        Out.Subject=ESubject::PlayerState;
        Out.Seat=Subject.Mid(3,Subject.Len()-4);
    }
    else return Subject==TEXT("pawn") || Subject==TEXT("ps") ? TEXT("name_the_player") : TEXT("unknown_subject");
    if(Out.Subject==ESubject::Pawn || Out.Subject==ESubject::PlayerState)
    {
        const auto* Owner=Find(Out.Seat);
        if(!Owner || Owner->Seat!=Out.Seat) return TEXT("unknown_seat");
    }
    Out.Key=Out.Machine+TEXT("/")+Out.Rest;
    return {};
}

FStateSubject FPeers::ServerSubject(const FPeerPath& Path)
{
    FStateSubject Out;
    auto* Server=Find(TEXT("@s"));
    if(!Server || !Server->World.IsValid()) { Out.Reason=TEXT("no_server"); return Out; }
    UWorld& World=*Server->World.Get();
    switch(Path.Subject)
    {
    case ESubject::Pawn:
    case ESubject::PlayerState:
    {
        const auto* Owner=Find(Path.Seat);
        if(!Owner) { Out.Reason=TEXT("player_left"); break; }
        APlayerState* State=ServerState(*Server,*Owner);
        if(Path.Subject==ESubject::PlayerState)
        {
            Out.Object=State;
            if(!State) Out.Reason=TEXT("null_object");
        }
        else if(APawn* Pawn=State ? State->GetPawn() : nullptr; Alive(Pawn)) Out.Object=Pawn;
        else Out.Reason=TEXT("requires_pawn");
        break;
    }
    case ESubject::GameState:
        Out.Object=World.GetGameState();
        if(!Out.Object) Out.Reason=TEXT("null_object");
        break;
    case ESubject::GameMode:
        Out.Object=World.GetAuthGameMode();
        if(!Out.Object) Out.Reason=TEXT("null_object");
        break;
    case ESubject::Actor:
        ResolveWorldSubject(World,nullptr,Path.Parsed.SubjectText(),Out);
        if(!Out.Object && Out.Count==0) Out.Reason=TEXT("not_found");
        break;
    }
    return Out;
}

// A misspelt name is refused before any input, as long as the server has the object to check it on.
// An object that is not there yet is waited for.
FString FPeers::Preflight(FSeries& Series,const FObject& Help)
{
    const FStateSubject Theirs=ServerSubject(Series.Path);
    if(Series.Path.Subject==ESubject::Actor && Theirs.Count>1)
    {
        Help->SetNumberField(TEXT("count"),Theirs.Count);
        return TEXT("ambiguous_actor");
    }
    if(!Theirs.Object) return {};
    FStatePath Probe=Series.Path.Parsed;
    const FString Why=Probe.Bind(Theirs,Help);
    for(const auto* Wrong:{TEXT("no_property"),TEXT("filtered_name"),TEXT("not_exposed"),TEXT("not_a_value"),
        TEXT("unsupported_type"),TEXT("invalid_index"),TEXT("too_deep"),TEXT("no_component"),TEXT("no_attribute"),
        TEXT("ambiguous_attribute"),TEXT("unknown_tag"),TEXT("invalid_path")})
        if(Why==Wrong) return Why;
    if(Why.IsEmpty() && !Series.Condition.Op.IsEmpty()) return Series.Condition.Check(Probe.Type());
    return {};
}

void FPeers::Look(FSeries& Series,double Ms)
{
    FStatePoint Point;
    Point.Ms=FMath::RoundToDouble(Ms*10)/10;
    FStateValue& Value=Point.Value;
    const ESubject Kind=Series.Path.Subject;
    auto* Server=Find(TEXT("@s"));
    auto* View=Find(Series.Path.Machine);
    if(!Server || !Server->World.IsValid() || !View || !View->World.IsValid()) Value.Reason=TEXT("player_left");
    else
    {
        FStateSubject Theirs;
        // "#exists" asks about the name, so once its actor is gone the next one of that name answers.
        if(Kind==ESubject::Actor && Series.Path.Parsed.IsExists() && !Series.Server.IsExplicitlyNull() &&
            !Alive(Series.Server.Get()))
        {
            Series.Server.Reset();
            Series.NextSearch=0;
        }
        if(Kind==ESubject::Actor && !Series.Server.IsExplicitlyNull())
        {
            // An actor is looked for by name once. One that is destroyed stays gone, so that a new one cannot
            // answer for its value.
            Theirs.Object=Series.Server.Get();
            if(!Alive(Theirs.Object)) { Theirs.Object=nullptr; Theirs.Reason=TEXT("gone"); }
        }
        else if(Kind==ESubject::Actor && Ms<Series.NextSearch) Theirs.Reason=Series.Searched;
        else
        {
            Theirs=ServerSubject(Series.Path);
            Series.Searched=Theirs.Reason;
            Series.NextSearch=Ms+200;
            Series.Server=Theirs.Object;
        }
        UObject* Mine=nullptr;
        FString Why=Theirs.Reason;
        if(View->World==Server->World) Mine=Theirs.Object;
        else if(Kind==ESubject::GameMode) Why=TEXT("server_only");
        else if(Kind==ESubject::GameState) { Mine=View->World->GetGameState(); Why=TEXT("not_present"); }
        else if(Theirs.Object)
        {
            Mine=Counterpart(*Server,*View,Theirs.Object);
            Why=TEXT("not_present");
        }
        // The server no longer has it, and the copy this machine had may live on for a moment.
        else if(Alive(Series.Object.Get())) Mine=Series.Object.Get();

        UActorComponent* Part=nullptr;
        bool Missing=false;
        const FString& Component=Series.Path.Parsed.ComponentName();
        if(Alive(Mine) && !Component.IsEmpty())
        {
            Part=ViewPart(*View,Mine,Theirs.Object,Component,Missing);
            if(Missing) Why=TEXT("component_not_present");
        }
        if(!Alive(Mine) || Missing)
        {
            if(Why.IsEmpty()) Why=TEXT("not_present");
            Series.Object.Reset();
            if(!Series.Path.Parsed.IsExists() || !Absence(Why)) Value.Reason=Why;
        }
        else
        {
            if(Series.Object.Get()!=Mine || Series.Part.Get()!=Part)
            {
                Series.Bound=Series.Path.Parsed;
                FStateSubject Found;
                Found.Object=Mine;
                Value.Reason=Series.Bound.Bind(Found,MakeShared<FJsonObject>(),Part);
                if(Value.Reason.IsEmpty()) { Series.Object=Mine; Series.Part=Part; }
            }
            if(Value.Reason.IsEmpty()) Value=Series.Bound.Read();
            if(Kind==ESubject::Pawn)
            {
                Point.Object=GuidOf(View->Driver.Get(),Mine);
                if(Point.Object.IsEmpty()) Point.Object=Mine->GetName();
            }
        }
    }
    if(!Series.Condition.Op.IsEmpty() && Value.Available())
        Point.Met=Series.Condition.Check(Value.Type).IsEmpty() && Series.Condition.Match(Value);
    if(!Series.Points.IsEmpty())
    {
        const FStatePoint& Last=Series.Points.Last();
        if(Same(Last.Value,Value) && Last.Value.Reason==Value.Reason && Last.Object==Point.Object && Last.Met==Point.Met)
            return;
        // A full series keeps what it ends on.
        if(Series.Points.Num()>=MaxPoints || PointCount>=MaxPointsTotal)
        {
            Series.Points.Last()=MoveTemp(Point);
            Series.Truncated=true;
            return;
        }
    }
    Series.Points.Add(MoveTemp(Point));
    ++PointCount;
}

bool FPeers::AddSeries(TArray<FSeries>& Into,FSeries&& Series)
{
    const auto Server=[&](const FSeries& S){ return S.Path.Machine==TEXT("@s") && S.Path.Rest==Series.Path.Rest; };
    if(Series.Path.Machine==TEXT("@s"))
        Into.RemoveAll([&](const FSeries& S){ return S.Hidden && Server(S); });
    else if(!Into.ContainsByPredicate(Server))
    {
        // The server's value is what the others are compared with and explained from.
        if(Into.Num()>=MaxSeries) return false;
        FSeries Copy;
        Copy.Path=Series.Path;
        Copy.Path.Machine=TEXT("@s");
        Copy.Path.Key=TEXT("@s/")+Copy.Path.Rest;
        Copy.Hidden=true;
        Into.Add(MoveTemp(Copy));
    }
    if(Into.Num()>=MaxSeries) return false;
    Into.Add(MoveTemp(Series));
    return true;
}

FString FPeers::ReadPaths(const FObject& Q,TArray<FSeries>& Out,const FObject& Help)
{
    const FValues* List=nullptr;
    if(!Q->HasField(TEXT("paths"))) return {};
    if(!Q->TryGetArrayField(TEXT("paths"),List)) return TEXT("invalid_path");
    if(List->Num()>16) return TEXT("too_many_paths");
    for(const auto& Item:*List)
    {
        FSeries Series;
        FString Text;
        FObject Entry;
        if(Item->Type==EJson::Object)
        {
            Entry=Item->AsObject();
            Text=Field(Entry,TEXT("path"));
            Series.Id=Field(Entry,TEXT("id"));
        }
        else if(Item->Type!=EJson::String || !Item->TryGetString(Text)) return TEXT("invalid_path");
        Help->SetStringField(TEXT("path"),Text);
        if(const FString Why=ParsePath(Text,TEXT("@s"),Series.Path); !Why.IsEmpty()) return Why;
        if(Entry && Entry->HasField(TEXT("cmp")))
            if(const FString Why=Series.Condition.Expect(Entry); !Why.IsEmpty()) return Why;
        if(const FString Why=Preflight(Series,Help); !Why.IsEmpty()) return Why;
        if(!AddSeries(Out,MoveTemp(Series))) return TEXT("too_many_paths");
    }
    Help->RemoveField(TEXT("path"));
    return {};
}

FObject FPeers::ReadState(const FObject& Q)
{
    auto Help=MakeShared<FJsonObject>();
    TArray<FSeries> Series;
    if(const FString Why=ReadPaths(Q,Series,Help); !Why.IsEmpty())
    {
        auto R=Status(Why);
        Merge(Help,R);
        return R;
    }
    TGuardValue<int32> Budget(PointCount,0);    // A read takes none of a running run's points.
    FValues Rows;
    for(auto& S:Series)
    {
        if(S.Hidden) continue;
        Look(S,0);
        const FStatePoint& Point=S.Points.Last();
        auto Row=MakeShared<FJsonObject>();
        Row->SetStringField(TEXT("path"),S.Path.Key);
        if(Point.Value.Available()) Row->SetField(TEXT("value"),Point.Value.Json());
        else Row->SetStringField(TEXT("unavailable"),Point.Value.Reason);
        if(S.Object.IsValid()) Row->SetStringField(TEXT("class"),S.Object->GetClass()->GetName().Left(128));
        if(const auto* N=Find(S.Path.Machine))
        {
            Row->SetStringField(TEXT("WorldId"),N->Id);
            Row->SetNumberField(TEXT("tick"),N->Tick);
        }
        Rows.Add(MakeShared<FJsonValueObject>(Row));
    }
    auto R=Status(TEXT("ok"));
    R->SetArrayField(TEXT("values"),Rows);
    return R;
}

// Why a machine shows something other than the server, from what the engine declares.
FObject FPeers::Explain(const FSeries& View,TArray<FSeries>& All)
{
    auto* Server=Find(TEXT("@s"));
    auto* Node=Find(View.Path.Machine);
    if(!Server || !Node || Node==Server || View.Points.IsEmpty()) return nullptr;
    FSeries* Truth=All.FindByPredicate([&](const FSeries& S){
        return S.Path.Machine==TEXT("@s") && S.Path.Rest==View.Path.Rest; });
    if(!Truth || Truth->Points.IsEmpty()) return nullptr;
    const FStateValue& Mine=View.Points.Last().Value;
    const FStateValue& Theirs=Truth->Points.Last().Value;
    if(Same(Mine,Theirs)) return nullptr;

    auto R=MakeShared<FJsonObject>();
    R->SetStringField(TEXT("path"),View.Path.Key);
    const auto Say=[&R](const TCHAR* Reason,const TCHAR* Detail,bool Expected=false)->FObject {
        R->SetStringField(TEXT("reason"),Reason);
        R->SetStringField(TEXT("detail"),Detail);
        if(Expected) R->SetBoolField(TEXT("expected"),true);
        return R;
    };
    if(Mine.Reason==TEXT("server_only")) return Say(TEXT("server_only"),TEXT("Only the server has this."),true);
    if(!Theirs.Available())
        return Say(TEXT("cause_unknown"),TEXT("The server has no value to compare with."));

    APlayerState* State=ServerState(*Server,*Node);
    const auto* Player=State ? Cast<APlayerController>(State->GetOwner()) : nullptr;
    const auto Owns=[Player](const AActor* Actor){
        return Actor && Player && Player->GetNetConnection() && Actor->GetNetConnection()==Player->GetNetConnection();
    };
    auto* Mirror=Cast<AActor>(View.Object.Get());
    const bool Autonomous=Mirror && Mirror->GetLocalRole()==ROLE_AutonomousProxy;

    auto* Subject=Cast<AActor>(Truth->Server.Get());
    TArray<FStateLink> Links=Truth->Bound.Links();
    // Where this machine has no copy, no rule about a property can be what left the value out.
    const bool NoCopy=Mine.Reason==TEXT("not_present") || Mine.Reason==TEXT("component_not_present");
    const AActor* Holding=nullptr;    // The last actor the path goes through, which holds the value.
    bool Push=false;
    for(int32 I=0; I<Links.Num(); ++I)
    {
        const FStateLink& Link=Links[I];
        if(!Link.Holder) continue;
        auto* Component=Cast<UActorComponent>(Link.Holder);
        AActor* Actor=Component ? Component->GetOwner() : Cast<AActor>(Link.Holder);
        if(!Actor) Actor=Link.Holder->GetTypedOuter<AActor>();
        if(Actor) Holding=Actor;
        R->SetStringField(TEXT("class"),Link.Holder->GetClass()->GetName().Left(128));
        if(Actor && !Actor->GetIsReplicated())
            return Say(TEXT("actor_not_replicated"),
                TEXT("The actor does not replicate, so a client has its own copy or none."));
        if(Actor && Actor->bOnlyRelevantToOwner && !Owns(Actor))
            return Say(TEXT("only_relevant_to_owner"),TEXT("Only the actor's owner receives it."),true);
        if(Component && !Component->GetIsReplicated())
            return Say(TEXT("component_not_replicated"),
                TEXT("The actor replicates and the component holding the value does not."));
        if(NoCopy || !Link.Property) continue;
        // A reference to a part that every machine makes for itself needs no replication.
        if(Links.IsValidIndex(I+1) && Links[I+1].Holder && Actor && Links[I+1].Holder->IsIn(Actor) &&
            Links[I+1].Holder->IsNameStableForNetworking()) continue;
        R->SetStringField(TEXT("property"),Link.Property->GetName().Left(128));
        const TCHAR* Local=TEXT("The property is not replicated, so each machine sets its own. If it mirrors a ")
            TEXT("replicated value, the code that updates it did not run or did not set it there.");
        if(!Link.Property->HasAnyPropertyFlags(CPF_Net)) return Say(TEXT("not_replicated"),Local);
        if(Link.Skipped) return Say(TEXT("not_replicated"),TEXT("This struct member is marked NotReplicated."));
        const FLifetimeProperty* Sent=Lifetime(Link.Holder->GetClass(),Link.Property);
        if(!Sent) return Say(TEXT("not_replicated"),
            TEXT("The property is marked replicated but the class never registers it, so it is not sent."));
        const bool Owner=Owns(Actor);
        switch(Sent->Condition)
        {
        case COND_OwnerOnly:
        case COND_ReplayOrOwner:
            if(!Owner) return Say(TEXT("owner_only"),
                TEXT("Only the owner receives this property, so this client is not expected to have it."),true);
            break;
        case COND_SkipOwner:
            if(Owner) return Say(TEXT("skip_owner"),TEXT("This property is sent to everyone but the owner."),true);
            break;
        case COND_SimulatedOnly:
        case COND_SimulatedOnlyNoReplay:
        case COND_SimulatedOrPhysics:
        case COND_SimulatedOrPhysicsNoReplay:
            if(Autonomous) return Say(TEXT("only_simulated"),
                TEXT("This property is not sent to the client that controls the actor."),true);
            break;
        case COND_AutonomousOnly:
            if(!Autonomous) return Say(TEXT("only_autonomous"),
                TEXT("This property is sent only to the client that controls the actor."),true);
            break;
        case COND_InitialOnly:
            return Say(TEXT("initial_only"),TEXT("This property is sent once, when the actor first arrives."),true);
        case COND_InitialOrOwner:
            if(!Owner) return Say(TEXT("initial_only"),
                TEXT("Only the owner receives changes to this property."),true);
            break;
        case COND_ReplayOnly:
        case COND_Never:
            return Say(TEXT("never_sent"),TEXT("This property is never sent to a player."),true);
        case COND_Custom:
        case COND_Dynamic:
            return Say(TEXT("game_condition"),TEXT("Whether this property is sent depends on a condition the game sets."));
        default: break;
        }
        Push|=Sent->bIsPushBased;
    }
    R->RemoveField(TEXT("class"));
    R->RemoveField(TEXT("property"));

    // Only a change that was seen: this machine's value moved while the server's, watched too, did not.
    // That other machines agree with the server says nothing about how this one came to differ.
    int32 Moves=0;
    for(int32 I=1; I<View.Points.Num(); ++I)
        if(View.Points[I].Value.Available() && View.Points[I-1].Value.Available() &&
            !Same(View.Points[I].Value,View.Points[I-1].Value)) ++Moves;
    if(Mine.Available() && Truth->Points.Num()==1 && Moves)
        return Say(TEXT("changed_here"),
            TEXT("The server did not change it and this machine differs: it changed its own copy."));
    if(const AActor* Asleep=Holding ? Holding : Subject; Asleep && Asleep->NetDormancy>DORM_Awake)
        return Say(TEXT("actor_dormant"),TEXT("The actor is dormant, so changes are not sent until it wakes."));
    if(!Mine.Available())
        return Say(TEXT("not_present"),TEXT("This machine does not have it yet, or it is not relevant to it."));
    if(Push && PushModel()) R->SetStringField(TEXT("possible"),TEXT("never_marked_dirty"));
    return Say(TEXT("cause_unknown"),
        TEXT("Nothing declared explains it. The value may be replicated and not yet or never sent."));
}

void FPeers::ReportState(TArray<FSeries>& Series,const FObject& Into)
{
    FValues Rows,Explained;
    TSet<FString> Told;    // Several checks may read one path. It is explained once.
    for(auto& S:Series)
    {
        // A player who left since the last look is reported as such.
        if(!Find(S.Path.Machine)) Look(S,S.Points.IsEmpty() ? 0 : S.Points.Last().Ms);
        auto Row=MakeShared<FJsonObject>();
        Row->SetStringField(TEXT("path"),S.Path.Key);
        if(!S.Id.IsEmpty()) Row->SetStringField(TEXT("id"),S.Id);
        if(S.Hidden) Row->SetBoolField(TEXT("reference"),true);
        if(S.LastSample>=0) Row->SetNumberField(TEXT("last_sample_ms"),S.LastSample);
        FValues Points;
        for(const auto& P:S.Points)
        {
            auto Point=MakeShared<FJsonObject>();
            Point->SetNumberField(TEXT("ms"),P.Ms);
            if(P.Value.Available()) Point->SetField(TEXT("value"),P.Value.Json());
            else Point->SetStringField(TEXT("unavailable"),P.Value.Reason);
            if(!S.Condition.Op.IsEmpty()) Point->SetBoolField(TEXT("met"),P.Met);
            if(!P.Object.IsEmpty()) Point->SetStringField(TEXT("pawn"),P.Object);
            Points.Add(MakeShared<FJsonValueObject>(Point));
        }
        Row->SetArrayField(TEXT("points"),Points);
        if(S.Truncated) Row->SetBoolField(TEXT("truncated"),true);
        Rows.Add(MakeShared<FJsonValueObject>(Row));
        if(auto Why=Told.Contains(S.Path.Key) ? FObject() : Explain(S,Series))
        {
            Told.Add(S.Path.Key);
            Explained.Add(MakeShared<FJsonValueObject>(Why));
        }
    }
    Into->SetArrayField(TEXT("state"),Rows);
    if(Explained.Num()) Into->SetArrayField(TEXT("explain"),Explained);
}

void FPeers::NameDropped(const FObject& Holder)
{
    const FValues* Calls=nullptr;
    auto* Server=Find(TEXT("@s"));
    if(!Server || !Server->Driver.IsValid() || !Holder->TryGetArrayField(TEXT("dropped_calls"),Calls)) return;
    for(const auto& Item:*Calls)
    {
        const FObject Row=Item->AsObject();
        const FString Name=Field(Row,TEXT("actor"));
        // The warning does not say which client. Names that lead to different actors are left alone.
        const UObject* Found=nullptr;
        bool Unsure=false;
        for(const auto& N:Nodes)
        {
            if(N.Server || !N.World.IsValid() || !N.Driver.IsValid()) continue;
            for(TActorIterator<AActor> It(N.World.Get());It;++It)
            {
                if(It->GetName()!=Name) continue;
                const UObject* Object=SameObject(N.Driver.Get(),*It,Server->Driver.Get(),Server->World.Get());
                if(!Object) continue;
                Unsure|=Found && Found!=Object;
                Found=Object;
            }
        }
        if(Found && !Unsure) Row->SetStringField(TEXT("server_actor"),Found->GetName().Left(128));
    }
}

void FPeers::Watch(FNode& Node,double Ms)
{
    for(auto& S:Sampled)
    {
        // A player who left is marked at the next tick of any world, or a return before the end of the run
        // would leave no trace.
        const FNode* Of=Find(S.Path.Machine);
        if(Of==&Node)
        {
            Look(S,Ms);
            if(Trial) S.LastSample=Ms;
        }
        else if(!Of && (S.Points.IsEmpty() || S.Points.Last().Value.Reason!=TEXT("player_left"))) Look(S,Ms);
    }
}

void FPeers::Waits(FNode& Node,double Now)
{
    TArray<TPair<FString,FString>> Ended;
    for(auto& L:Lanes)
    {
        if(!L.Until || !L.Left || L.PressedAt<0) continue;
        auto* Machine=Find(L.Until->Path.Machine);
        if(Machine && Machine!=&Node) continue;
        FSeries& Series=*L.Until;
        Look(Series,Now-Start);
        const FStatePoint& Last=Series.Points.Last();
        const auto Value=[&]{ return Last.Value.Available() ? Last.Value.Json() :
            MakeShared<FJsonValueString>(Last.Value.Reason); };
        // A wait on a pawn ends with that pawn, unless the lane follows its player's next one.
        bool Replaced=false;
        if(Series.Path.Subject==ESubject::Pawn)
        {
            UObject* Current=ServerSubject(Series.Path).Object;
            const auto* Seat=DrivenSeat(L.Seat);
            if(L.Waited.IsExplicitlyNull()) L.Waited=Current;
            else if(!(Seat && Seat->Follow)) Replaced=!L.Waited.IsValid() || Current!=L.Waited.Get();
        }
        // What another pawn shows does not meet the wait. That no pawn is there still can, as in
        // pawn(@c2)#exists=false, and such a point was read from none.
        if(Last.Met && !(Replaced && !Last.Object.IsEmpty()))
        {
            L.Left=0;
            L.Receipt->SetNumberField(TEXT("met_ms"),Now-Start);
            L.Receipt->SetField(TEXT("value"),Value());
            // Met at its first look, so it says nothing about what the input did.
            if(Series.Points.Num()==1 && !Series.Truncated) L.Receipt->SetBoolField(TEXT("already_true"),true);
            if(Machine!=Find(L.Seat))
                L.Receipt->SetStringField(TEXT("coordination"),TEXT("Read on another machine, which this player could not see."));
            continue;
        }
        FString Why;
        if(!Machine) Why=TEXT("player_left");
        else if(Replaced) Why=TEXT("pawn_gone");
        if(Why.IsEmpty() && Now-L.PressedAt>=L.Within)
        {
            const bool Arrived=Series.Points.ContainsByPredicate([](const FStatePoint& P){return P.Value.Available();});
            Why=Arrived ? TEXT("wait_unmet") : TEXT("wait_never_arrived");
        }
        if(Why.IsEmpty()) continue;
        L.Receipt->SetField(TEXT("value"),Value());
        Ended.Emplace(L.Seat,Why);
    }
    for(const auto& E:Ended) EndSeat(E.Key,E.Value);
}
}
