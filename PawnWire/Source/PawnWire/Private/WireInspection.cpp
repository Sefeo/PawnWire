// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "WireInspection.h"
#include "PawnWireAdapter.h"
#include "WireVersions.h"
#include "StatePath.h"
#include "UObject/UnrealType.h"
#include "WireSchema.h"

namespace PawnWire
{
namespace
{
struct FReportEntry
{
    FString Name;
    FActorReport Read;
    FString ActorClass;
};
TMap<uint64,FReportEntry> Reports;
uint64 ReportSerial=0;
TArray<FCaptureReport> CaptureEntries;

const FReportEntry* Lookup(const FString& Name)
{
    for (const auto& Item:Reports)
        if (Item.Value.Name==Name) return &Item.Value;
    return nullptr;
}

using FValue = TSharedPtr<FJsonValue>;

// One budget per provider. Never export whole properties, execute getters,
// walk object references, or serialize a provider's raw JSON directly.
struct FInspection
{
    int Examined=0, Nodes=0, Characters=0;
    bool Partial=false;

    bool Allow()
    {
        if (++Examined<=128 && Nodes<40 && Characters<1024) return true;
        Partial=true;
        return false;
    }

    static bool Visible(const FString& Key)
    {
        return !Key.IsEmpty() && Key.Len()<=64 && !PrivateName(Key) && !NoisyName(Key);
    }

    FValue String(const FString& S)
    {
        int Count=FMath::Min3(S.Len(),200,1024-Characters);
        if (Count<S.Len())
        {
            Partial=true;
            if (Count && S[Count-1]>=0xd800 && S[Count-1]<=0xdbff) --Count;
        }
        Characters+=Count;
        return MakeShared<FJsonValueString>(S.Left(Count));
    }

    FValue Number(double N)
    {
        if (!FMath::IsFinite(N)) { Partial=true; return {}; }
        return MakeShared<FJsonValueNumber>(N);
    }

    FObject Fields(const UStruct* Type,const void* Data,int Depth)
    {
        auto Out=MakeShared<FJsonObject>();
        for (TFieldIterator<FProperty> It(Type); It; ++It)
        {
            const auto* P=*It;
            if (P->GetOwnerStruct()->GetOutermost()->GetName()==TEXT("/Script/Engine")) break;
            if (!Allow()) break;
            if (!P->HasAnyPropertyFlags(CPF_BlueprintVisible) || P->ArrayDim!=1 ||
                P->HasAnyPropertyFlags(CPF_Deprecated|CPF_EditorOnly) ||
                !Visible(P->GetName())) continue;
            if (auto V=Property(P,P->ContainerPtrToValuePtr<void>(Data),Depth))
                Out->SetField(P->GetName(),V);
        }
        return Out;
    }

    FValue Property(const FProperty* P,const void* Data,int Depth)
    {
        ++Nodes;
        if (CastField<FStrProperty>(P)) return String(*static_cast<const FString*>(Data));
        if (auto* N=CastField<FNameProperty>(P)) return String(N->GetPropertyValue(Data).ToString());
        if (auto* B=CastField<FBoolProperty>(P)) return MakeShared<FJsonValueBoolean>(B->GetPropertyValue(Data));
        if (auto* E=CastField<FEnumProperty>(P))
            return String(E->GetEnum()->GetNameStringByValue(E->GetUnderlyingProperty()->GetSignedIntPropertyValue(Data)));
        if (auto* N=CastField<FNumericProperty>(P))
        {
            if (auto* E=N->GetIntPropertyEnum()) return String(E->GetNameStringByValue(N->GetSignedIntPropertyValue(Data)));
            if (N->IsFloatingPoint()) return Number(N->GetFloatingPointPropertyValue(Data));
            if (CastField<FUInt64Property>(P)) return String(LexToString(N->GetUnsignedIntPropertyValue(Data)));
            if (CastField<FInt64Property>(P)) return String(LexToString(N->GetSignedIntPropertyValue(Data)));
            return Number(double(N->GetSignedIntPropertyValue(Data)));
        }
        if (auto* S=CastField<FStructProperty>(P))
        {
            if (Depth>=2) { Partial=true; return {}; }
            return MakeShared<FJsonValueObject>(Fields(S->Struct,Data,Depth+1));
        }
        if (auto* A=CastField<FArrayProperty>(P))
        {
            if (Depth>=2) { Partial=true; return {}; }
            FScriptArrayHelper Array(A,Data);
            FValues Rows;
            for (int I=0; I<Array.Num(); ++I)
            {
                if (I>=8 || !Allow()) { Partial=true; break; }
                auto V=Property(A->Inner,Array.GetRawPtr(I),Depth+1);
                if (!V) { Partial=true; break; }
                Rows.Add(V);
            }
            return MakeShared<FJsonValueArray>(Rows);
        }
        --Nodes;
        return {};
    }

    FValue ReportValue(const FValue& V,int Depth)
    {
        if (!V) { Partial=true; return {}; }
        ++Nodes;
        if (V->Type==EJson::Boolean) return MakeShared<FJsonValueBoolean>(V->AsBool());
        if (V->Type==EJson::Number) return Number(V->AsNumber());
        if (V->Type==EJson::String) return String(V->AsString());
        if (Depth<2 && V->Type==EJson::Object && V->AsObject())
            return MakeShared<FJsonValueObject>(ReportFields(V->AsObject(),Depth+1));
        if (Depth<2 && V->Type==EJson::Array)
        {
            FValues Rows;
            for (const auto& Item:V->AsArray())
            {
                if (Rows.Num()>=8 || !Allow()) { Partial=true; break; }
                auto Row=ReportValue(Item,Depth+1);
                if (!Row) break;
                Rows.Add(Row);
            }
            return MakeShared<FJsonValueArray>(Rows);
        }
        Partial=true;
        return {};
    }

    FObject ReportFields(const FObject& Source,int Depth)
    {
        auto Out=MakeShared<FJsonObject>();
        for (const auto& Pair:Source->Values)
        {
            if (!Allow()) break;
            if (!Visible(FString(Pair.Key))) continue;
            if (auto V=ReportValue(Pair.Value,Depth)) Out->SetField(Pair.Key,V);
        }
        return Out;
    }
};
}

// Why a report cannot be registered. Empty when it can.
static FString Problem(const FReport& R)
{
    if (!Schema::Identifier(R.Name) || !R.Name.Contains(TEXT(".")))
        return TEXT("the name needs a dot and up to 64 letters, digits, '_' or '.', such as board.walker");
    if (!R.Read) return TEXT("a report needs its Read function");
    if (Reports.Num()>=16) return TEXT("16 reports are registered, and that is the limit");
    if (Lookup(R.Name)) return TEXT("another report has this name");
    if (R.bCapture && (!R.Target || !*R.Target)) return TEXT("a captured report needs its Target function");
    if (R.ActorClass.Len()>128) return TEXT("the actor class has more than 128 characters");
    for (TCHAR C:R.ActorClass) if (!FChar::IsAlnum(C) && C!='_')
        return TEXT("the actor class must be a class name without its path");
    return {};
}

uint64 AddReport(int32 Header,FReport* R)
{
    const void* Caller=PLATFORM_RETURN_ADDRESS();
    if (!Accept(Header,Caller,Header==PAWNWIRE_ADAPTER_VERSION ? &R->Name : nullptr,[&]{ return Problem(*R); })) return 0;
    ++ReportSerial;
    if (R->bCapture) CaptureEntries.Add(FCaptureReport{ReportSerial,R->Name,MoveTemp(R->Target)});
    Reports.Add(ReportSerial,FReportEntry{MoveTemp(R->Name),MoveTemp(R->Read),MoveTemp(R->ActorClass)});
    return ReportSerial;
}

const TArray<FCaptureReport>& CaptureReports() { return CaptureEntries; }

void UnregisterReport(uint64 Token)
{
    check(IsInGameThread());
    CaptureEntries.RemoveAll([Token](const FCaptureReport& Entry){ return Entry.Token==Token; });
    Reports.Remove(Token);
}

bool HasReport(const FString& Name) { return Lookup(Name)!=nullptr; }

FValues ReportNames()
{
    FValues Names;
    for (const auto& Item:Reports) Names.Add(MakeShared<FJsonValueString>(Item.Value.Name));
    return Names;
}

static void DescribeReport(const FObject& Row,const FReportEntry& Entry)
{
    Row->SetStringField(TEXT("name"),Entry.Name);
    Row->SetStringField(TEXT("kind"),TEXT("actor_report"));
    Row->SetStringField(TEXT("access"),TEXT("read_only"));
    Row->SetStringField(TEXT("command"),TEXT("inspect HANDLE --report ")+Entry.Name);
    if (CaptureEntries.ContainsByPredicate([&](const FCaptureReport& Source){return Source.Name==Entry.Name;}))
        Row->SetStringField(TEXT("capture"),TEXT("Full"));
    if (!Entry.ActorClass.IsEmpty()) Row->SetStringField(TEXT("actor_class"),Entry.ActorClass);
}

FValues ReportDescriptors()
{
    FValues Rows;
    for (const auto& Item:Reports)
    {
        auto Row=MakeShared<FJsonObject>();
        DescribeReport(Row,Item.Value);
        Rows.Add(MakeShared<FJsonValueObject>(Row));
    }
    return Rows;
}

FObject ReportRouteError(const FString& Name)
{
    auto Row=Status(TEXT("wrong_surface_kind"));
    if (const auto* Entry=Lookup(Name)) DescribeReport(Row,*Entry);
    Row->SetStringField(TEXT("hint"),TEXT("Use nearby to find the actor, then inspect HANDLE --report ")+Name);
    return Row;
}

FObject MissingInspectionActor(const FString& Handle)
{
    // LiveId generates t/w, eight hex digits, a dash and a decimal serial.
    bool Valid=Handle.Len()>=11 && (Handle[0]=='t' || Handle[0]=='w') && Handle[9]=='-';
    for (int32 I=1;Valid && I<Handle.Len();++I)
        if (I!=9) Valid=I<9 ? FChar::IsHexDigit(Handle[I]) : FChar::IsDigit(Handle[I]);
    auto Row=Status(Valid ? TEXT("stale_actor") : TEXT("invalid_actor_handle"));
    Row->SetStringField(TEXT("hint"),TEXT("Use nearby for a live actor handle or pass the current mesh watch ID for its owner. Player aliases such as p1 are unsupported."));
    return Row;
}

FObject InspectValues(const UObject& Object)
{
    FInspection Reader;
    auto Result=Status(TEXT("ok"));
    Result->SetStringField(TEXT("quality"),TEXT("exploratory"));
    Result->SetStringField(TEXT("name"),Object.GetName().Left(128));
    Result->SetStringField(TEXT("class"),Object.GetClass()->GetName().Left(128));
    Result->SetObjectField(TEXT("fields"),Reader.Fields(Object.GetClass(),&Object,0));
    Result->SetBoolField(TEXT("truncated"),Reader.Partial);
    return Result;
}

FObject InspectActor(const AActor& Actor,const FString& Report)
{
    FInspection Reader;
    FObject Fields;
    if (Report.IsEmpty()) Fields=Reader.Fields(Actor.GetClass(),&Actor,0);
    else
    {
        const auto* Entry=Lookup(Report);
        if (!Entry) return Status(TEXT("unknown_report"));
        auto Raw=Entry->Read(Actor);
        if (!Raw) return Status(TEXT("report_unavailable"));
        Fields=Reader.ReportFields(Raw,0);
    }
    auto Result=Status(TEXT("ok"));
    Result->SetStringField(TEXT("quality"),TEXT("exploratory"));
    Result->SetStringField(TEXT("name"),Actor.GetName().Left(128));
    Result->SetObjectField(TEXT("fields"),Fields);
    Result->SetBoolField(TEXT("truncated"),Reader.Partial);
    if (!Report.IsEmpty()) Result->SetStringField(TEXT("report"),Report);
    return Result;
}
}
