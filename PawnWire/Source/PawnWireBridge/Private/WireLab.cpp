// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "WireLab.h"
#include "InputSchedule.h"
#include "WireSchema.h"
#include "GameFramework/Pawn.h"
#include "GameFramework/Controller.h"

namespace PawnWire
{
namespace
{
TMap<uint64,TSharedPtr<FLabDefinition>> Definitions;
uint64 Generation=0;

TSharedPtr<FLabDefinition> FindDefinition(const FString& Name)
{
    for (const auto& P:Definitions) if (P.Value->Name.Equals(Name,ESearchCase::CaseSensitive)) return P.Value;
    return {};
}

bool AllowedClass(UClass* Type)
{
    if (!IsValid(Type) || !Type->IsChildOf(AActor::StaticClass()) ||
        Type->IsChildOf(APawn::StaticClass()) || Type->IsChildOf(AController::StaticClass()) ||
        Type->HasAnyClassFlags(CLASS_Abstract|CLASS_Deprecated|CLASS_NewerVersionExists)) return false;
    const auto* Default=Type->GetDefaultObject<AActor>();
    return Default && !Default->GetIsReplicated();
}

bool Keys(FObject Data,std::initializer_list<const TCHAR*> Names)
{
    for (const auto& P:Data->Values)
    {
        bool Known=false;
        for (const auto* Key:Names) if (P.Key==Key) { Known=true; break; }
        if (!Known) return false;
    }
    return true;
}

bool Fact(const FString& Name)
{
    const auto* C=FAdapters::ResolveCapability(Name);
    return C && C->Name.Equals(Name,ESearchCase::CaseSensitive) && C->Kind==TEXT("fact") && C->Query && C->Args.IsEmpty();
}

bool ParseGuards(FObject Data,const TCHAR* Phase,TArray<FLabRun::FGuard>& Out)
{
    const FValues* Rows=nullptr;
    if (!Data->TryGetArrayField(Phase,Rows) || Rows->IsEmpty() || Rows->Num()>16) return false;
    TSet<FString> Names;
    TSet<TPair<FString,FString>> Fields;
    for (const auto& Row:*Rows)
    {
        const FValues* Parts=nullptr;
        if (!Row->TryGetArray(Parts) || Parts->Num()!=3 ||
            (*Parts)[0]->Type!=EJson::String || (*Parts)[1]->Type!=EJson::String) return false;
        auto& Guard=Out.AddDefaulted_GetRef();
        Guard.Name=(*Parts)[0]->AsString();
        Guard.Key=(*Parts)[1]->AsString();
        Guard.Expected=(*Parts)[2];
        if (Guard.Expected->Type==EJson::Number)
        {
            const double N=Guard.Expected->AsNumber();
            if (!FMath::IsFinite(N) || FMath::Abs(N)>9007199254740991. || N!=double(int64(N))) return false;
        }
        if (!Fact(Guard.Name)) return false;
        auto Test=MakeShared<FJsonObject>();
        Test->SetField(Guard.Key,Guard.Expected);
        if (!Schema::Matches(FAdapters::ResolveCapability(Guard.Name)->Fields,Test,true)) return false;
        // Each identifier may contain dots. Preserve the boundary between them.
        bool Duplicate=false;
        Fields.Add(TPair<FString,FString>(Guard.Name,Guard.Key),&Duplicate);
        if (Duplicate) return false;
        Names.Add(Guard.Name);
    }
    return Names.Num()<=4;
}
}

uint64 AddLabDefinition(int32 Version,FLabDefinition* D)
{
    if (!IsInGameThread() || Version!=PAWNWIRE_LAB_VERSION || !D ||
        !Schema::Identifier(D->Name) || !D->Name.Contains(TEXT(".")) ||
        !Schema::Matches(D->Args) || !D->Placement || !D->Initialize || !D->Ready || !D->Release ||
        !AllowedClass(D->Class.Get()) || Definitions.Num()>=32 || FindDefinition(D->Name)) return 0;
    Definitions.Add(++Generation,MakeShared<FLabDefinition>(MoveTemp(*D)));
    return Generation;
}

void UnregisterLabDefinition(uint64 Token)
{
    check(IsInGameThread());
    if (Definitions.Remove(Token)) ++Generation;
}

uint64 FLabRun::Revision() { return Generation; }

FObject FLabRun::Describe()
{
    auto Result=MakeShared<FJsonObject>();
    Result->SetNumberField(TEXT("revision"),Generation);
    for (const auto& P:Definitions) Result->SetStringField(P.Value->Name,P.Value->Args);
    return Result;
}

// Preserve the ordinary host comparison for old batches. For managed
// submissions changed string case or a changed scalar type is a new request.
bool FLabRun::SameSubmission(const FObject& A,const FObject& B)
{
    FString Left,Right;
    return FJsonSerializer::Serialize(A.ToSharedRef(),TJsonWriterFactory<>::Create(&Left)) &&
        FJsonSerializer::Serialize(B.ToSharedRef(),TJsonWriterFactory<>::Create(&Right)) &&
        Left.Equals(Right,ESearchCase::CaseSensitive);
}

bool FLabRun::Program(const FObject& Q,const FValues& Steps,bool Guard)
{
    // A guarded case may name its expected errors, which the caller then reads. A Lab program may not.
    if (!Keys(Q,{TEXT("ticket"),TEXT("op"),TEXT("test"),TEXT("id"),TEXT("target"),TEXT("steps"),TEXT("timeout"),
        TEXT("adapter_revision"),TEXT("expected_world"),TEXT("profile"),TEXT("sent_s"),TEXT("delta"),
        TEXT("allow_errors")}) || (!Guard && Q->HasField(TEXT("allow_errors"))) ||
        (Q->HasField(TEXT("delta")) && Field(Q,TEXT("delta"))!=TEXT("off"))) return false;
    bool Pressed=false, Bound=false;
    TSet<FString> Labels;
    for (int32 I=0;I<Steps.Num();++I)
    {
        auto S=Steps[I]->AsObject();
        const auto Cmd=Field(S,TEXT("cmd"));
        if (!I)
        {
            if (Guard)
            {
                if (!Cmd.Equals(TEXT("guard"),ESearchCase::CaseSensitive) || !Keys(S,{TEXT("cmd"),TEXT("args")})) return false;
                continue;
            }
            if (Cmd!=TEXT("setup") || Field(S,TEXT("operation"))!=TEXT("prepare") ||
                !Keys(S,{TEXT("cmd"),TEXT("operation"),TEXT("args")})) return false;
        }
        else if (Cmd==TEXT("key"))
        {
            if (Guard && (Bound || Field(S,TEXT("test"))!=TEXT("key"))) return false;
            Pressed=true;
            if (!Keys(S,{TEXT("cmd"),TEXT("test"),TEXT("key"),TEXT("ticks"),TEXT("timeout")}) ||
                Field(S,TEXT("key")).Equals(TEXT("Escape"),ESearchCase::IgnoreCase) ||
                !S->HasTypedField<EJson::Number>(TEXT("ticks"))) return false;
            const double Ticks=S->GetNumberField(TEXT("ticks"));
            if (Guard && (!(Ticks>=1 && Ticks<=300) || Ticks!=int32(Ticks))) return false;
        }
        else if (Cmd==TEXT("inputs"))
        {
            if (Guard && (Bound || Field(S,TEXT("test"))!=TEXT("inputs"))) return false;
            Pressed=true;
            // Check every name and interval before anything in the program runs.
            FInputSchedule Schedule;
            if (!Keys(S,{TEXT("cmd"),TEXT("test"),TEXT("controls"),TEXT("ticks"),TEXT("timeout")}) ||
                !Schedule.Compile(S).IsEmpty()) return false;
        }
        else if (Cmd==TEXT("wait"))
        {
            if ((Guard && Bound) || !Keys(S,{TEXT("cmd"),TEXT("seconds")})) return false;
        }
        else if (Cmd==TEXT("adapter"))
        {
            const FObject* Args=nullptr;
            if (Guard && (!Pressed || Field(S,TEXT("bind")).IsEmpty() ||
                !S->TryGetObjectField(TEXT("args"),Args) || !(*Args)->Values.IsEmpty())) return false;
            if (Guard)
            {
                const FString Label=Field(S,TEXT("bind"));
                if (Labels.Contains(Label) || Label.Len()>48) return false;
                for (int32 J=0;J<Label.Len();++J)
                {
                    const TCHAR C=Label[J];
                    if (!(C>='A' && C<='Z') && !(C>='a' && C<='z') &&
                        (!J || (C!='_' && !(C>='0' && C<='9')))) return false;
                }
                Labels.Add(Label);
            }
            Bound=true;
            if (!Keys(S,{TEXT("cmd"),TEXT("name"),TEXT("mode"),TEXT("args"),TEXT("bind")}) ||
                Field(S,TEXT("mode"))!=TEXT("read") || !Fact(Field(S,TEXT("name")))) return false;
        }
        else return false;
    }
    return !Guard || Bound;
}

FString FLabRun::ParseStart(const FObject& A,const FValues& Steps,UWorld& W,const FString& WorldId,const FString& Package)
{
    const FObject* Contracts=nullptr;
    if (Package.IsEmpty() || !Field(A,TEXT("package")).Equals(Package,ESearchCase::CaseSensitive) ||
        !Field(A,TEXT("project")).Equals(FApp::GetProjectName(),ESearchCase::CaseSensitive))
        return TEXT("case_host_mismatch");
    if (!Keys(A,{TEXT("project"),TEXT("package"),TEXT("facts"),TEXT("contracts")}) ||
        !A->TryGetObjectField(TEXT("contracts"),Contracts) || !ParseGuards(A,TEXT("facts"),Before))
        return TEXT("invalid_start");
    TSet<FString> Names;
    for (const auto& G:Before) Names.Add(G.Name);
    GuardQueries=Names.Num();
    for (const auto& V:Steps)
        if (Field(V->AsObject(),TEXT("cmd"))==TEXT("adapter")) Names.Add(Field(V->AsObject(),TEXT("name")));
    if ((*Contracts)->Values.Num()!=Names.Num()) return TEXT("invalid_start");
    for (const auto& Name:Names)
    {
        const FObject* Spec=nullptr;
        const auto* C=FAdapters::ResolveCapability(Name);
        double Version=0;
        if (!C || !(*Contracts)->TryGetObjectField(Name,Spec) || !Keys(*Spec,{TEXT("version"),TEXT("fields")}) ||
            !(*Spec)->HasTypedField<EJson::Number>(TEXT("version")) ||
            !(*Spec)->TryGetNumberField(TEXT("version"),Version) || Version!=C->Version ||
            !C->Fields.Equals(Field(*Spec,TEXT("fields")),ESearchCase::CaseSensitive)) return TEXT("adapter_changed");
    }
    GuardOnly=true;
    ExpectedPackage=Package;
    Origin=&W;
    WorldToken=WorldId;
    Ready=Before;
    return {};
}

FString FLabRun::Parse(const FObject& A,UWorld& W,const FString& WorldId)
{
    const FValues* CreateList=nullptr;
    double Version, Rev;
    if (!Keys(A,{TEXT("lab_setup"),TEXT("project"),TEXT("map"),TEXT("revision"),
        TEXT("before"),TEXT("ready"),TEXT("after"),TEXT("create")}) ||
        !A->HasTypedField<EJson::Number>(TEXT("lab_setup")) || !A->HasTypedField<EJson::Number>(TEXT("revision")) ||
        !A->TryGetNumberField(TEXT("lab_setup"),Version) || Version!=1 ||
        !A->TryGetArrayField(TEXT("create"),CreateList) || CreateList->Num()>8)
        return TEXT("invalid_prepare");
    if (!A->TryGetNumberField(TEXT("revision"),Rev) || Rev!=Generation) return TEXT("lab_registry_changed");
    if (!Field(A,TEXT("project")).Equals(FApp::GetProjectName(),ESearchCase::CaseSensitive) ||
        !Field(A,TEXT("map")).Equals(W.GetMapName().RightChop(W.StreamingLevelsPrefix.Len()),ESearchCase::CaseSensitive))
        return TEXT("case_host_mismatch");
    if (CreateList->IsEmpty() && A->HasField(TEXT("after"))) return TEXT("invalid_lab_guard");
    Registry=Generation;
    Origin=&W;
    WorldToken=WorldId;
    if (!ParseGuards(A,TEXT("before"),Before) || !ParseGuards(A,TEXT("ready"),Ready) ||
        ((!CreateList->IsEmpty() || A->HasField(TEXT("after"))) && !ParseGuards(A,TEXT("after"),After)))
        return TEXT("invalid_lab_guard");
    for (const auto& Value:*CreateList)
    {
        const FObject* Spec=nullptr;
        const FObject* Args=nullptr;
        if (!Value->TryGetObject(Spec) || !Keys(*Spec,{TEXT("type"),TEXT("args")}) ||
            !(*Spec)->TryGetObjectField(TEXT("args"),Args)) return TEXT("invalid_prepare");
        const auto Name=Field(*Spec,TEXT("type"));
        auto D=FindDefinition(Name);
        if (!D || !D->Class.IsValid()) return TEXT("unknown_lab_type");
        if (!Schema::Matches(D->Args,*Args)) return TEXT("invalid_lab_args");
        auto& Item=Items.AddDefaulted_GetRef();
        Item.Name=Name;
        Item.Args=*Args;
        Item.Id=FGuid::NewGuid();
    }
    return {};
}

bool FLabRun::Snapshot(FLiveAdapters& Source,const TArray<FGuard>& Guards,FCheck Valid)
{
    TMap<FString,FObject> Read;
    GuardIndex=0;
    for (const auto& G:Guards)
    {
        ++GuardIndex;
        auto& Value=Read.FindOrAdd(G.Name);
        if (!Value)
        {
            if (!Valid()) return Fail(TEXT("lab_interrupted"));
            Value=Source.FreshFact(G.Name);
            if (!Valid()) return Fail(TEXT("lab_interrupted"));
            if (!Value) return Fail(TEXT("lab_fact_unavailable"));
        }
        auto Actual=Value->TryGetField(G.Key);
        if (!Actual || Actual->Type!=G.Expected->Type) return Fail(TEXT("lab_fact_unavailable"));
        if (Actual->Type==EJson::Number && (FMath::Abs(Actual->AsNumber())>9007199254740991. ||
            Actual->AsNumber()!=double(int64(Actual->AsNumber())))) return Fail(TEXT("lab_fact_unavailable"));
        if (Actual->Type==EJson::String ?
            !Actual->AsString().Equals(G.Expected->AsString(),ESearchCase::CaseSensitive) :
            !FJsonValue::CompareEqual(*Actual,*G.Expected)) return Fail(GuardOnly ? TEXT("wrong_start") : TEXT("lab_mismatch"));
    }
    GuardIndex=0;
    return true;
}

bool FLabRun::Create(UWorld& W,FLiveAdapters& Source,FCheck Valid,TFunctionRef<void()> Mark)
{
    for (auto& Item:Items)
    {
        auto D=FindDefinition(Item.Name);
        if (!D || !Valid()) return Fail(TEXT("lab_interrupted"));
        const bool Placed=D->Placement(W,*Item.Args,Item.Transform);
        if (!Valid()) return Fail(TEXT("lab_interrupted"));
        if (!Placed || !Item.Transform.IsValid() || !AllowedClass(D->Class.Get())) return Fail(TEXT("placement_refused"));
    }
    if (!Snapshot(Source,Before,Valid)) return false;
    Phase=TEXT("create");
    for (auto& Item:Items)
    {
        auto D=FindDefinition(Item.Name);
        if (!D || !Valid()) return Fail(TEXT("lab_interrupted"));
        Item.Slot=FLabActor::Reserve(W);
        Mark();
        auto* Actor=FLabActor::Spawn(Item.Slot.ToSharedRef(),D->Class.Get(),Item.Transform);
        if (!Valid()) return Fail(TEXT("lab_interrupted"));
        if (!Actor) return Fail(Item.Slot->WasAllocated() ? TEXT("lab_actor_lost") : TEXT("spawn_refused"));
        if (!Intact(W,true)) return Fail(TEXT("unexpected_actor"));
        Item.Entered=true;
        const bool Initialized=D->Initialize(*Actor,*Item.Args,Item.Id);
        if (!Valid()) return Fail(TEXT("lab_interrupted"));
        if (!Initialized) return Fail(TEXT("initialization_failed"));
        if (!Intact(W,true)) return Fail(TEXT("lab_actor_lost"));
    }
    Sample=W.GetTimeSeconds();
    Created=true;
    Phase=TEXT("ready");
    return true;
}

bool FLabRun::Intact(const UWorld& W,bool CheckPlacement) const
{
    for (const auto& Item:Items)
    {
        if (!Item.Slot) break;
        const auto D=FindDefinition(Item.Name);
        auto* Actor=Item.Slot->Current(W);
        if (!D || !Actor || Actor->GetClass()!=D->Class.Get() || Actor->GetIsReplicated() ||
            (CheckPlacement && !Actor->GetActorTransform().Equals(Item.Transform,.01))) return false;
    }
    return true;
}

bool FLabRun::Prepared(UWorld& W,FLiveAdapters& Source,FCheck Valid)
{
    for (auto& Item:Items)
    {
        auto D=FindDefinition(Item.Name);
        auto* Actor=Item.Slot->Current(W);
        if (!D || !Valid() || !Actor || Actor->GetClass()!=D->Class.Get() ||
            Actor->GetIsReplicated() || !Actor->HasActorBegunPlay() ||
            !Actor->GetActorTransform().Equals(Item.Transform,.01)) return Fail(TEXT("lab_not_ready"));
        const bool ReadyNow=D->Ready(*Actor,Item.Id);
        if (!Valid()) return Fail(TEXT("lab_interrupted"));
        if (!ReadyNow || !Intact(W,true)) return Fail(TEXT("lab_not_ready"));
    }
    if (!Snapshot(Source,Ready,Valid)) return false;
    if (!Intact(W,true)) return Fail(TEXT("lab_actor_lost"));
    Phase=TEXT("body");
    return true;
}

bool FLabRun::Dispose(UWorld& W,FCheck Valid)
{
    bool Ok=true;
    for (int32 I=Items.Num()-1; I>=0; --I)
    {
        auto& Item=Items[I];
        if (!Item.Slot || !Item.Slot->WasAllocated()) continue;
        auto D=FindDefinition(Item.Name);
        if (!D || !Valid() || Item.Attempted) return false;
        auto* Actor=Item.Slot->Current(W);
        if (Actor && (Actor->GetIsReplicated() || Actor->GetClass()!=D->Class.Get())) return false;
        Item.Attempted=true;
        Item.Released=D->Release(W,Actor,Item.Id);
        if (!Valid()) return false;
        Ok &= Item.Released;
        if (auto* Current=Item.Slot->Current(W))
        {
            if (Current->GetIsReplicated() || Current->GetClass()!=D->Class.Get()) return false;
            const bool Requested=Current->Destroy(false,false);
            if (!Valid()) return false;
            Ok &= Requested;
        }
    }
    Sample=W.GetTimeSeconds();
    return Ok;
}

bool FLabRun::Confirm(FLiveAdapters& Source,FCheck Valid)
{
    for (const auto& Item:Items)
        if (Item.Slot && Item.Slot->WasAllocated() &&
            (!Item.Released || !Item.Slot->ConfirmedGone())) return false;
    return Snapshot(Source,After,Valid);
}

void FLabRun::Evidence(FObject Result)
{
    if (GuardOnly)
    {
        if (FailedPhase) Result->SetStringField(TEXT("guard_phase"),FailedPhase);
        if (GuardIndex) Result->SetNumberField(TEXT("guard_index"),GuardIndex);
        return;
    }
    FValues List;
    for (const auto& Item:Items)
    {
        auto R=MakeShared<FJsonObject>();
        R->SetNumberField(TEXT("ordinal"),List.Num()+1);
        R->SetBoolField(TEXT("allocated"),Item.Slot && Item.Slot->WasAllocated());
        R->SetBoolField(TEXT("init_started"),Item.Entered);
        R->SetBoolField(TEXT("release_called"),Item.Attempted);
        R->SetBoolField(TEXT("released"),Item.Released);
        R->SetBoolField(TEXT("gone"),Result->HasField(TEXT("lab_observation_tick")) && Item.Slot && Item.Slot->ConfirmedGone());
        List.Add(MakeShared<FJsonValueObject>(R));
    }
    Result->SetArrayField(TEXT("lab_objects"),List);
    if (FailedPhase) Result->SetStringField(TEXT("lab_failure_phase"),FailedPhase);
    if (!CleanupError.IsEmpty()) Result->SetStringField(TEXT("lab_cleanup_error"),CleanupError);
}
}
