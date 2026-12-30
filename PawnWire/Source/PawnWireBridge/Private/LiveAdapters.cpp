// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "LiveAdapters.h"
#include "WireInspection.h"
#include "WireObservation.h"
#include "WireSchema.h"
#include "Serialization/JsonSerializer.h"

namespace PawnWire
{
FObject FLiveAdapters::ReadPeer(UWorld& W,const FObject& Q)
{
    auto* C=ResolveCapability(Field(Q,TEXT("name")));
    const FObject* Args=nullptr;
    if(!C || !C->bMultiplayer || !C->Query || !Q->TryGetObjectField(TEXT("args"),Args) ||
        !Schema::Matches(C->Args,*Args)) return Status(TEXT("probe_unavailable"));
    auto Data=C->Query(W,*Args);
    if(!Data || !Schema::Matches(C->Fields,Data)) return Status(TEXT("invalid_probe"));
    auto Row=Status(TEXT("ok"));
    Row->SetObjectField(TEXT("fields"),Data);
    return Row;
}

FString FLiveAdapters::CheckFields(const FString& Name,FObject Expected)
{
    auto* C=ResolveCapability(Name);
    if(!C || !C->Query || !Expected || Expected->Values.IsEmpty() || !Schema::Matches(C->Fields,Expected,true))
        return TEXT("invalid_predicate");
    return {};
}

void FLiveAdapters::Arm(const FValues& Steps)
{
    Requested.Reset();
    for (const auto& V:Steps)
    {
        auto Step=V->AsObject();
        if (Field(Step,TEXT("cmd"))==TEXT("adapter")) Requested.Add(Field(Step,TEXT("name")));
    }
}

static void DescribeSignature(FObject Row,const FCapability& C)
{
    Row->SetStringField(TEXT("meaning"),C.Meaning);
    if(!C.Mapping.IsEmpty()) Row->SetStringField(TEXT("mapping"),C.Mapping);
    Row->SetStringField(TEXT("fields"),C.Fields);
    Row->SetStringField(TEXT("args"),C.Args);
    Row->SetBoolField(TEXT("query"),!!C.Query);
    if (C.ResolveSubject) Row->SetBoolField(TEXT("subject"),true);
    if (!C.Binding.IsEmpty()) Row->SetStringField(TEXT("binding"),C.Binding);
    Row->SetBoolField(TEXT("watch"),!!C.Subscribe);
    Row->SetBoolField(TEXT("multiplayer"),C.bMultiplayer);
    // What a clip keeps by itself: changes in any clip, or samples with Full history and Record only, as for reports.
    Row->SetStringField(TEXT("capture"),C.Subscribe ? TEXT("Any") :
        !C.CaptureTags.IsEmpty() || (C.bRecordLocal && C.Query && C.Args.IsEmpty()) ? TEXT("Full") : TEXT("None"));
}

static void DescribeErrors(FObject R,TArray<FString> Lines)
{
    Lines.Append(FAdapters::Refused());
    FValues Issues;
    for (const auto& Line:Lines) Issues.Add(MakeShared<FJsonValueString>(Line));
    if (Issues.Num()) R->SetArrayField(TEXT("adapter_errors"),Issues);
}

void FLiveAdapters::DescribePeers(FObject R,const TArray<FString>& FileErrors)
{
    FValues Rows;
    for(const auto& Pair:Capabilities())
    {
        const auto& C=Pair.Value;
        if(!C.bMultiplayer || (!C.Query && C.Kind!=TEXT("event"))) continue;
        auto Row=Status(ResolveCapability(C.Name) ? TEXT("ok") : TEXT("duplicate_name"));
        Row->SetStringField(TEXT("name"),C.Name);
        Row->SetStringField(TEXT("kind"),C.Kind);
        Row->SetNumberField(TEXT("version"),C.Version);
        DescribeSignature(Row,C);
        // Only events support peer subscriptions. Facts are read on demand.
        Row->SetBoolField(TEXT("watch"),C.Kind==TEXT("event"));
        Rows.Add(MakeShared<FJsonValueObject>(Row));
    }
    R->SetArrayField(TEXT("adapters"),Rows);
    R->SetNumberField(TEXT("adapter_revision"),CurrentRevision());
    DescribeErrors(R,FileErrors);
}

void FLiveAdapters::Describe(FObject R,const FCatalog& Catalog,bool Detail)
{
    if (Capabilities().IsEmpty() && Errors.IsEmpty() && Refused().IsEmpty()) return;
    FValues Rows;
    for (const auto& Pair:Capabilities())
    {
        const auto& C=Pair.Value;
        auto Row=Status(!ResolveCapability(C.Name)?TEXT("duplicate_name"):World.IsValid()?TEXT("ok"):TEXT("no_world"));
        Row->SetStringField(TEXT("name"),C.Name);
        Row->SetStringField(TEXT("kind"),C.Kind);
        Row->SetNumberField(TEXT("version"),C.Version);
        if (C.Kind==TEXT("action") && ResolveCapability(C.Name))
        {
            TArray<FString> MatchesList;
            for (const auto& B:Catalog.Actions)
                if (B.Asset.IsValid() && B.Asset->GetName()==C.Mapping) MatchesList.Add(B.Handle);
            if (MatchesList.Num()==1) Row->SetStringField(TEXT("handle"),MatchesList[0]);
            else Row->SetStringField(TEXT("status"),TEXT("missing_or_ambiguous_mapping"));
        }
        if (Detail) DescribeSignature(Row,C);
        Rows.Add(MakeShared<FJsonValueObject>(Row));
    }
    R->SetArrayField(TEXT("adapters"),Rows);
    R->SetNumberField(TEXT("adapter_revision"),CurrentRevision());
    DescribeErrors(R,Errors);
}

FString FLiveAdapters::Validate(FObject Q)
{
    auto* C=ResolveCapability(Field(Q,TEXT("name")));
    if (!C && World.IsValid() && HasReport(Field(Q,TEXT("name"))))
    {
        for (const auto& Pair:Capabilities())
            if (Pair.Value.Name==Field(Q,TEXT("name"))) return TEXT("missing_or_duplicate_adapter");
        return TEXT("wrong_surface_kind");
    }
    if (!C || !World.IsValid()) return TEXT("missing_or_duplicate_adapter");
    auto Mode=Field(Q,TEXT("mode"));
    const FObject* Args=nullptr;
    if (!Q->TryGetObjectField(TEXT("args"),Args) || !Args || !*Args) return TEXT("invalid_args");
    if (Mode==TEXT("wait"))
    {
        if (!C->Subscribe || !Schema::Matches(C->Fields,*Args,true)) return TEXT("invalid_wait");
        if (Cleanup.Contains(C->Name) && !Cleanup[C->Name]) return TEXT("binding_failed");
    }
    else if (Mode!=TEXT("read") || C->Kind!=TEXT("fact") || !Schema::Matches(C->Args,*Args)) return TEXT("invalid_probe");
    return {};
}

// Managed guards require a fresh, query-only snapshot. Never publish the
// guard values to the recorder or return a cached subscription.
FObject FLiveAdapters::FreshFact(const FString& Name)
{
    const auto* C=ResolveCapability(Name);
    if (!C || !C->Query || !C->Args.IsEmpty() || C->Kind!=TEXT("fact") || !World.IsValid()) return {};
    Limits();
    if (++Calls>8) return {};
    auto Query=C->Query;
    const FString Fields=C->Fields;
    auto Data=Query(*World.Get(),MakeShared<FJsonObject>());
    if (!Data || !Schema::Matches(Fields,Data)) return {};
    FString Serialized;
    FObject Snapshot;
    if (!FJsonSerializer::Serialize(Data.ToSharedRef(),TJsonWriterFactory<>::Create(&Serialized)) ||
        FTCHARToUTF8(*Serialized).Length()>1024 ||
        !FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Serialized),Snapshot)) return {};
    return Snapshot;
}

FObject FLiveAdapters::Read(FObject Q,TFunction<FObject(UWorld*,const FSubject&)> Live)
{
    auto Error=Validate(Q);
    if (Error==TEXT("wrong_surface_kind")) return ReportRouteError(Field(Q,TEXT("name")));
    if (!Error.IsEmpty()) return Status(Error);
    const FString Name=Field(Q,TEXT("name"));
    auto* C=ResolveCapability(Name);
    auto Args=Q->GetObjectField(TEXT("args"));
    auto R=Status(TEXT("ok"));
    R->SetStringField(TEXT("name"),Name);
    R->SetStringField(TEXT("world"),Generation);
    if (Field(Q,TEXT("mode"))==TEXT("wait"))
    {
        if (!Armed || Lost) return Status(TEXT("adapter_gap"));
        for (int i=0;i<Events.Num();++i)
        {
            auto Row=Events[i];
            if (Field(Row,TEXT("name"))!=Name) continue;
            bool Match=true;
            for (const auto& Pair:Args->Values)
                if (!FJsonValue::CompareEqual(*Pair.Value,*Row->GetObjectField(TEXT("fields"))->TryGetField(Pair.Key))) Match=false;
            if (!Match) continue;
            R->SetObjectField(TEXT("adapter"),Row);
            Events.RemoveAt(i);
            return R;
        }
        return {};
    }
    if (C->Query)
    {
        Limits();
        if (++Calls>8) return Status(TEXT("probe_limit"));
        auto Data=C->Query(*World.Get(),Args);
        if (!Data || !Schema::Matches(C->Fields,Data))
        {
            auto Failure=Status(TEXT("probe_unavailable"));
            TArray<FString> Parts;
            C->Binding.ParseIntoArray(Parts,TEXT("/"),false);
            if (Parts.Num()==3)
            {
                auto* Subject=PropertySubject(*World.Get(),Parts[0],Parts[1]);
                Failure->SetStringField(TEXT("reason"),!IsValid(Subject)?TEXT("subject_unavailable"):
                    !Subject->GetClass()->FindPropertyByName(*Parts[2])?TEXT("missing_property"):TEXT("incompatible_property"));
            }
            else if (C->Binding.StartsWith(TEXT("pawn.tags ")))
                Failure->SetStringField(TEXT("reason"),TEXT("subject_unavailable"));
            return Failure;
        }
        FString Serialized;
        if (!FJsonSerializer::Serialize(Data.ToSharedRef(),TJsonWriterFactory<>::Create(&Serialized)) ||
            FTCHARToUTF8(*Serialized).Length()>1024) return Status(TEXT("probe_too_large"));
        FObject Snapshot;
        if (!FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Serialized),Snapshot)) return Status(TEXT("probe_unavailable"));
        R->SetObjectField(TEXT("fields"),Snapshot);
        if (Live && C->ResolveSubject)
            R->SetObjectField(TEXT("subject"),Live(World.Get(),C->ResolveSubject(*World.Get(),*Snapshot)));
        if (Recording) Publish(Name,Snapshot,true,Args);
    }
    else if (State.Contains(Name)) R->SetObjectField(TEXT("adapter"),State[Name]);
    else return Status(TEXT("unknown_state"));
    return R;
}
}
