// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "LiveSurface.h"
#include "Components/MeshComponent.h"
#include "Engine/Texture.h"
#include "Materials/MaterialInstance.h"
#include "GameFramework/Actor.h"
#include "Engine/World.h"

namespace PawnWire
{
FSurfaceValue FSurfaceValue::Read(UMaterialInterface* Mat,const FName& Key,const FSurfaceValue* Like)
{
    FSurfaceValue R;
    if (Key.IsNone()) return R;
    const FMaterialParameterInfo Info(Key);
    float Number;
    FLinearColor Color;
    UTexture* Map=nullptr;
    if ((!Like || Like->Scalar.IsSet()) && Mat->GetScalarParameterValue(Info,Number) && FMath::IsFinite(Number)) R.Scalar=Number;
    if ((!Like || Like->Vector.IsSet()) && Mat->GetVectorParameterValue(Info,Color) && FMath::IsFinite(Color.R) &&
        FMath::IsFinite(Color.G) && FMath::IsFinite(Color.B) && FMath::IsFinite(Color.A)) R.Vector=Color;
    if ((!Like || !Like->Texture.IsExplicitlyNull()) && Mat->GetTextureParameterValue(Info,Map) && IsValid(Map)) R.Texture=Map;
    return R;
}

double FSurfaceValue::Distance(const FSurfaceValue& Other) const
{
    if (Scalar.IsSet()!=Other.Scalar.IsSet() || Vector.IsSet()!=Other.Vector.IsSet() || Texture!=Other.Texture) return 1e9;
    double D=Scalar.IsSet() ? FMath::Abs(double(*Scalar)-*Other.Scalar) : 0;
    if (Vector.IsSet())
        for (int32 I=0;I<4;++I) D=FMath::Max(D,FMath::Abs(double(Vector->Component(I))-Other.Vector->Component(I)));
    return D;
}

FObject FSurfaceValue::Json() const
{
    auto Row=MakeShared<FJsonObject>();
    if (Scalar.IsSet()) Row->SetNumberField(TEXT("scalar"),*Scalar);
    if (Vector.IsSet())
    {
        FValues Channels;
        for (float V:{Vector->R,Vector->G,Vector->B,Vector->A}) Channels.Add(MakeShared<FJsonValueNumber>(V));
        Row->SetArrayField(TEXT("vector"),Channels);
    }
    if (const auto* Map=Texture.Get())
    {
        Row->SetStringField(TEXT("texture"),Map->GetPathName().Left(384));
        Row->SetBoolField(TEXT("transient"),Map->HasAnyFlags(RF_Transient) || Map->GetOutermost()==GetTransientPackage());
        Row->SetNumberField(TEXT("width"),Map->GetSurfaceWidth());
        Row->SetNumberField(TEXT("height"),Map->GetSurfaceHeight());
    }
    if (Row->Values.IsEmpty()) Row->SetBoolField(TEXT("unavailable"),true);
    return Row;
}

FString FSurfaceRead::Arm(UMeshComponent* Component,const FObject& Query)
{
    if (!IsValid(Component) || !Component->IsRegistered()) return TEXT("stale_mesh");
    double Index=0;
    if (Query->HasField(TEXT("slot")) && (!Query->HasTypedField<EJson::Number>(TEXT("slot")) ||
        !Query->TryGetNumberField(TEXT("slot"),Index) || !(Index>=0 && Index<Component->GetNumMaterials()) ||
        Index!=int32(Index))) return TEXT("invalid_slot");
    Slot=int32(Index);
    if (Slot>=Component->GetNumMaterials()) return TEXT("invalid_slot");
    if (Query->HasField(TEXT("parameters")))
    {
        const FValues* List;
        if (!Query->TryGetArrayField(TEXT("parameters"),List) || List->IsEmpty() || List->Num()>8)
            return TEXT("invalid_parameters");
        for (auto& Value:*List)
        {
            FString Name;
            if (Value->Type!=EJson::String || !Value->TryGetString(Name) || Name.Len()>128 ||
                Name.TrimStartAndEnd().IsEmpty() || Names.ContainsByPredicate([&](const FString& N){
                    return N.Equals(Name,ESearchCase::IgnoreCase);
                })) return TEXT("invalid_parameters");
            Names.Add(Name);
        }
    }
    Mesh=Component;
    Owner=Component->GetOwner();
    Material=Component->GetMaterial(Slot);
    if (!Material.IsValid()) return TEXT("missing_material");
    Before=Sample(Material.Get());
    Start=Component->GetWorld()->GetTimeSeconds();
    for (const FString& Name:Names)
    {
        auto& T=Tracks.AddDefaulted_GetRef();
        T.Key=FName(*Name,FNAME_Find);
        T.Base=T.Peak=FSurfaceValue::Read(Material.Get(),T.Key);
    }
    return {};
}

void FSurfaceRead::Watch()
{
    if (!Mesh.IsValid() || !Mesh->IsRegistered() || !Mesh->GetWorld() || Slot>=Mesh->GetNumMaterials()) return;
    auto* Current=Mesh->GetMaterial(Slot);
    if (!IsValid(Current)) return;
    const int32 Ms=FMath::RoundToInt((Mesh->GetWorld()->GetTimeSeconds()-Start)*1000);
    if (Current!=Material.Get())
    {
        if (OtherFirst<0) { OtherFirst=Ms; Other=Current->GetPathName().Left(384); }
        OtherLast=Ms;
        return;
    }
    for (int32 I=0;I<Names.Num();++I)
    {
        auto& T=Tracks[I];
        const auto Value=FSurfaceValue::Read(Current,T.Key,&T.Base);
        const double D=Value.Distance(T.Base);
        if (D<=0) continue;
        if (T.First<0) T.First=Ms;
        T.Last=Ms;
        if (D>T.Most) { T.Most=D; T.Peak=Value; }
    }
}

FObject FSurfaceRead::Sample(UMaterialInterface* Mat) const
{
    auto Result=MakeShared<FJsonObject>();
    Result->SetStringField(TEXT("material"),Mat->GetPathName().Left(384));
    if (auto* Instance=Cast<UMaterialInstance>(Mat))
        Result->SetStringField(TEXT("parent"),GetPathNameSafe(Instance->Parent.Get()).Left(384));
    if (Names.IsEmpty())
    {
        // Keep one budget per type so scalar-heavy materials still expose textures.
        auto List=[&](const TCHAR* Kind, EMaterialParameterType Type)
        {
            TArray<FMaterialParameterInfo> Infos;
            TArray<FGuid> Ids;
            Mat->GetAllParameterInfoOfType(Type,Infos,Ids);
            FValues Entries;
            for (const auto& Info:Infos)
            {
                if (Info.Association!=EMaterialParameterAssociation::GlobalParameter)
                { Result->SetBoolField(TEXT("layers_skipped"),true); continue; }
                if (Entries.Num()==16 || Info.Name.ToString().Len()>128)
                { Result->SetBoolField(TEXT("partial"),true); break; }
                Entries.Add(MakeShared<FJsonValueString>(Info.Name.ToString()));
            }
            Result->SetArrayField(Kind,Entries);
        };
        List(TEXT("scalar"),EMaterialParameterType::Scalar);
        List(TEXT("vector"),EMaterialParameterType::Vector);
        List(TEXT("texture"),EMaterialParameterType::Texture);
        return Result;
    }
    auto Values=MakeShared<FJsonObject>();
    for (const FString& Name:Names) Values->SetObjectField(Name,FSurfaceValue::Read(Mat,FName(*Name,FNAME_Find)).Json());
    Result->SetObjectField(TEXT("parameters"),Values);
    return Result;
}

FObject FSurfaceRead::Finish() const
{
    auto R=MakeShared<FJsonObject>();
    R->SetNumberField(TEXT("slot"),Slot);
    R->SetObjectField(TEXT("before"),Before);
    if (!Mesh.IsValid() || !Owner.IsValid() || !Mesh->IsRegistered() || Mesh->GetOwner()!=Owner.Get())
    { R->SetBoolField(TEXT("binding_lost"),true); return R; }
    R->SetStringField(TEXT("component"),Mesh->GetName().Left(128));
    R->SetStringField(TEXT("owner"),Owner->GetName().Left(128));
    auto* Current=Slot<Mesh->GetNumMaterials() ? Mesh->GetMaterial(Slot) : nullptr;
    if (!IsValid(Current)) { R->SetBoolField(TEXT("material_lost"),true); return R; }
    const bool Swapped=Current!=Material.Get();
    R->SetBoolField(TEXT("material_changed"),Swapped);
    if (Swapped) R->SetObjectField(TEXT("after"),Sample(Current));
    else if (!Names.IsEmpty())
    {
        auto A=Before->GetObjectField(TEXT("parameters"));
        auto B=Sample(Current)->GetObjectField(TEXT("parameters"));
        auto Changes=MakeShared<FJsonObject>();
        for (auto& Pair:B->Values)
            if (!FJsonValue::CompareEqual(*Pair.Value,*A->Values.FindChecked(Pair.Key)))
                Changes->SetField(Pair.Key,Pair.Value);
        R->SetObjectField(TEXT("changed"),Changes);
    }
    auto During=MakeShared<FJsonObject>();
    if (!Swapped && OtherFirst>=0)
    {
        auto Row=MakeShared<FJsonObject>();
        Row->SetStringField(TEXT("material"),Other);
        Row->SetNumberField(TEXT("first_ms"),OtherFirst);
        Row->SetNumberField(TEXT("last_ms"),OtherLast);
        During->SetObjectField(TEXT("slot_material"),Row);
    }
    for (int32 I=0;!Swapped && I<Names.Num();++I)
    {
        const auto& T=Tracks[I];
        if (T.First<0 || T.Peak.Distance(FSurfaceValue::Read(Current,T.Key,&T.Base))<=T.Most*.01) continue;
        auto Row=T.Peak.Json();
        Row->SetNumberField(TEXT("first_ms"),T.First);
        Row->SetNumberField(TEXT("last_ms"),T.Last);
        During->SetObjectField(Names[I],Row);
    }
    if (During->Values.Num()) R->SetObjectField(TEXT("during"),During);
    return R;
}
}
