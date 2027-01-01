// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "WireProbes.h"
#include "Misc/App.h"
#include "WireRecorder.h"
#include "PlayState.h"
#include "GameFramework/PhysicsVolume.h"
#include "GameFramework/PlayerState.h"
#include "GameplayTagAssetInterface.h"
#include "PhysicalMaterials/PhysicalMaterial.h"
#include "Components/PrimitiveComponent.h"

namespace PawnWire
{
static bool Qualifies(const FString& Name)
{
    for (auto Word : {TEXT("Power"),TEXT("Mode"),TEXT("State"),TEXT("Element"),TEXT("Stance"),TEXT("Glid"),TEXT("Jump"),
        TEXT("Swim"),TEXT("Sprint"),TEXT("Dash"),TEXT("Target"),TEXT("Aim"),TEXT("Attack"),TEXT("Weapon"),
        TEXT("Held"),TEXT("Equip"),TEXT("Ability"),TEXT("Cooldown"),TEXT("Charge"),TEXT("Stamina"),
        TEXT("Health"),TEXT("Mana"),TEXT("Shield"),TEXT("Ammo"),TEXT("Gravity"),TEXT("MaxWalkSpeed"),
        TEXT("Flight"),TEXT("Block"),TEXT("Crouch"),TEXT("Climb"),TEXT("Active"),TEXT("Carry")})
        if (Name.Contains(Word)) return true;
    return false;
}

void FProbes::Discover(FRecorder& R,APlayerController* PC)
{
    auto Prior = MoveTemp(Fields);
    Fields.Reset();
    Abilities.Reset();
    const bool Full = Detailed(R,TEXT("state"));
    const int Limit = Full ? 80 : 24;
    auto Inspect = [&](UObject* O,int Budget)
    {
        if (!R.Retains(TEXT("state")) || !IsValid(O)) return;
        int Examined = 0;
        for (TFieldIterator<FProperty> It(O->GetClass()); It && Fields.Num()<Limit && Budget>0 && ++Examined<=256; ++It)
        {
            FProperty* P = *It;
            if (P->ArrayDim!=1 || P->HasAnyPropertyFlags(CPF_Deprecated|CPF_EditorOnly)) continue;
            const bool Enum = CastField<FEnumProperty>(P) || (CastField<FByteProperty>(P) && CastFieldChecked<FByteProperty>(P)->Enum);
            if (!Enum && !CastField<FBoolProperty>(P) && !CastField<FNumericProperty>(P) && !CastField<FObjectProperty>(P)) continue;
            const FString Package = P->GetOwnerClass()->GetOutermost()->GetName();
            if (Package.StartsWith(TEXT("/Engine/")) || Package==TEXT("/Script/Engine") ||
                Package==TEXT("/Script/CoreUObject")) continue;
            const FString Field = P->GetName();
            if (Field.Contains(TEXT("Password")) || Field.Contains(TEXT("Secret")) || Field.Contains(TEXT("Token"))) continue;
            const bool Preferred = Qualifies(Field);
            if (!Enum && !Preferred && (Field.Contains(TEXT("Elapsed")) || Field.Contains(TEXT("Timestamp")) || Field.Contains(TEXT("FrameCount")))) continue;
            if (!Enum && !Preferred && !P->HasAnyPropertyFlags(CPF_BlueprintVisible|CPF_Net)) continue;
            if (CastField<FObjectProperty>(P) && !CastFieldChecked<FObjectProperty>(P)->PropertyClass->IsChildOf(AActor::StaticClass())) continue;
            FWatch W;
            W.Object = O;
            W.Property = P;
            W.Priority = (Package.StartsWith(TEXT("/Game/")) || Package==FString(TEXT("/Script/"))+FApp::GetProjectName() ? 4 : 1)
                + (Enum?2:0) + (Preferred?2:0);
            if (auto* Old = Prior.FindByPredicate([&](const FWatch& Item){return Item.Object==W.Object && Item.Property.Get()==P;}))
            { W.Last=Old->Last; W.ChangedAt=Old->ChangedAt; }
            Fields.Add(MoveTemp(W));
            --Budget;
        }
    };
    Inspect(R.Player.Get(),Full ? 32 : 10);
    Inspect(PC,Full ? 12 : 4);
    auto* ASC = FindObject<UClass>(nullptr,TEXT("/Script/GameplayAbilities.AbilitySystemComponent"));
    for (AActor* Owner : {static_cast<AActor*>(R.Player.Get()),static_cast<AActor*>(PC),static_cast<AActor*>(PC->GetPlayerState<APlayerState>())})
    {
        if (!Owner) continue;
        int N = 0;
        for (auto* C : Owner->GetComponents())
        {
            if (++N>48) break;
            if (!IsValid(C)) continue;
            if (R.Retains(TEXT("gas")) && ASC && C->IsA(ASC)) Abilities.Add(C);
            if (C->GetClass()->GetOutermost()->GetName().StartsWith(TEXT("/Script/Engine"))) continue;
            if (Fields.Num()<Limit) Inspect(C,Full?12:4);
        }
    }
}

void FProbes::Changed(FRecorder& R,FName Track,const FString& Object,const FString& Field,const FString& Value,bool Refresh)
{
    const FString Id = Track.ToString()+TEXT("/")+Object+TEXT("/")+Field;
    const auto* Old = States.Find(Id);
    const bool Delta=Old && !Old->Value.Equals(Value,ESearchCase::CaseSensitive);
    if (Old && !Delta && !Refresh) return;
    if (!Old && States.Num()>=128) { Lost(R,Track); return; }
    auto E = R.Make(Track,Delta ? TEXT("change") : TEXT("state"),TEXT("poll"));
    // Each refresh retains its own timestamp. Only immutable baseline data is shared.
    FData D;
    if (Old && !Delta) D=Old->Baseline.Pin();
    if (!D || !Field.Equals(D->GetStringField(TEXT("field")),ESearchCase::CaseSensitive) ||
        !Object.Equals(D->GetStringField(TEXT("object")),ESearchCase::CaseSensitive))
    {
        D=MakeShared<FJsonObject>();
        D->SetStringField(TEXT("object"),Object.Left(128));
        D->SetStringField(TEXT("field"),Field.Left(128));
        D->SetStringField(TEXT("value"),Value.Left(512));
        if (Delta) D->SetStringField(TEXT("before"),Old->Value.Left(512));
    }
    E.Detail=D;
    if (EmitRow(R,MoveTemp(E))>=0)
    {
        auto& Saved=States.FindOrAdd(Id);
        Saved.Value=Value;
        if (Delta) Saved.Baseline.Reset();
        else Saved.Baseline=D;
    }
    if (Delta && Track==TEXT("gas")) bEdge = true;
}

// Read only the reflected, loaded spec array. No dependency on the optional GAS module.
static FString ActiveSpecs(UActorComponent* C)
{
    const auto* Specs = FindFProperty<FStructProperty>(C->GetClass(),TEXT("ActivatableAbilities"));
    if (!Specs) return TEXT("unavailable");
    auto* Items = FindFProperty<FArrayProperty>(Specs->Struct,TEXT("Items"));
    auto* Inner = Items ? CastField<FStructProperty>(Items->Inner) : nullptr;
    if (!Inner) return TEXT("unavailable");
    auto* Count = FindFProperty<FByteProperty>(Inner->Struct,TEXT("ActiveCount"));
    auto* Ability = FindFProperty<FObjectProperty>(Inner->Struct,TEXT("Ability"));
    if (!Count || !Ability) return TEXT("unavailable");
    FScriptArrayHelper List(Items,Items->ContainerPtrToValuePtr<void>(Specs->ContainerPtrToValuePtr<void>(C)));
    TArray<FString> Active;
    for (int I=0; I<FMath::Min(64,List.Num()); ++I)
    {
        auto* Spec = List.GetRawPtr(I);
        if (Count->GetPropertyValue_InContainer(Spec))
            Active.Add(GetNameSafe(Ability->GetObjectPropertyValue_InContainer(Spec)));
    }
    if (List.Num()>64) Active.Add(TEXT("..."));
    return FString::Join(Active,TEXT(",")).Left(512);
}

void FProbes::State(FRecorder& R,APlayerController* PC,bool Refresh)
{
    auto* Pawn = R.Player.Get();
    auto* Move = Pawn->GetCharacterMovement();
    const FString Name = Pawn->GetName();
    auto Note = [&](FName Track,const TCHAR* Field,const FString& Value){Changed(R,Track,Name,Field,Value,Refresh);};
    Note(TEXT("state"),TEXT("movement"),FString::Printf(TEXT("%s/%d"),*UEnum::GetValueAsString(Move->MovementMode),Move->CustomMovementMode));
    Note(TEXT("state"),TEXT("movement_config"),FString::Printf(TEXT("gravity=%.3f jumpZ=%.1f walk=%.1f air=%.3f"),
        Move->GravityScale,Move->JumpZVelocity,Move->MaxWalkSpeed,Move->AirControl));
    const auto& Hit = Move->CurrentFloor.HitResult;
    auto* Surface = Hit.GetComponent();
    Note(TEXT("environment"),TEXT("floor"),FString::Printf(TEXT("%s/%s profile=%s material=%s"),
        *GetNameSafe(Hit.GetActor()),*GetNameSafe(Surface),Surface ? *Surface->GetCollisionProfileName().ToString() : TEXT("unknown"),
        Hit.PhysMaterial.IsValid() ? *Hit.PhysMaterial->GetName() : TEXT("unknown")));
    auto* Volume = Pawn->GetPhysicsVolume();
    if (Volume) Note(TEXT("environment"),TEXT("volume"),FString::Printf(TEXT("%s physics_volume_water=%d custom_water=unknown"),*Volume->GetName(),Volume->bWaterVolume));
    const bool Custom=R.HistoryMode()==EHistory::Custom;
    if ((Custom && R.Retains(TEXT("gas"))) || (!Custom && Detailed(R,TEXT("state"))))
    {
        if (auto* Tags = Cast<IGameplayTagAssetInterface>(Pawn))
        {
            FGameplayTagContainer Owned;
            Tags->GetOwnedGameplayTags(Owned);
            Note(Custom ? TEXT("gas") : TEXT("state"),TEXT("gameplay_tags"),Owned.ToStringSimple().Left(512));
        }
    }
    if (Detailed(R,TEXT("environment")))
    {
        if (auto* Floor = Hit.GetActor())
        {
            TArray<FString> Tags;
            for (int I=0; I<FMath::Min(8,Floor->Tags.Num()); ++I) Tags.Add(Floor->Tags[I].ToString());
            Note(TEXT("environment"),TEXT("floor_tags"),FString::Join(Tags,TEXT(",")).Left(384));
        }
        TArray<AActor*> Overlaps;
        Pawn->GetOverlappingActors(Overlaps);
        TArray<FString> Names;
        for (int I=0; I<FMath::Min(8,Overlaps.Num()); ++I) Names.Add(GetNameSafe(Overlaps[I]));
        Names.Sort();
        Note(TEXT("environment"),TEXT("overlaps"),FString::Join(Names,TEXT(",")).Left(384));
    }
    const double Time = FPlatformTime::Seconds();
    Fields.StableSort([Time](const FWatch& A,const FWatch& B){
        return A.Priority + (Time-A.ChangedAt<5 ? 10:0) > B.Priority + (Time-B.ChangedAt<5 ? 10:0);
    });
    int Rank = 0;
    for (auto& W : Fields)
    {
        auto* O = W.Object.Get();
        auto* P = W.Property.Get();
        if (!O || !P || !O->IsA(P->GetOwnerClass())) { bDiscover=true; continue; }
        FString V;
        if (auto* B = CastField<FBoolProperty>(P)) V = B->GetPropertyValue_InContainer(O) ? TEXT("true") : TEXT("false");
        else if (auto* E = CastField<FEnumProperty>(P))
            V = E->GetEnum()->GetNameStringByValue(E->GetUnderlyingProperty()->GetSignedIntPropertyValue(P->ContainerPtrToValuePtr<void>(O)));
        else if (auto* N = CastField<FNumericProperty>(P))
        {
            auto* Addr = P->ContainerPtrToValuePtr<void>(O);
            if (auto* Enum = N->GetIntPropertyEnum()) V = Enum->GetNameStringByValue(N->GetSignedIntPropertyValue(Addr));
            else V = N->IsFloatingPoint() ? FString::Printf(TEXT("%.2f"),N->GetFloatingPointPropertyValue(Addr)) :
                LexToString(N->GetSignedIntPropertyValue(Addr));
        }
        else if (auto* Ref = CastField<FObjectProperty>(P))
        {
            auto* A = Cast<AActor>(Ref->GetObjectPropertyValue_InContainer(O));
            V = GetNameSafe(A);
            if (IsValid(A) && A->GetWorld()==Pawn->GetWorld() && W.Last!=V && A!=PC) Track(R,A,TEXT("reference"));
        }
        ++Rank;
        const bool Delta = !W.Last.IsEmpty() && !W.Last.Equals(V,ESearchCase::CaseSensitive);
        if (Delta) W.ChangedAt=Time;
        if (!Delta && Rank>(Detailed(R,TEXT("state")) ? 36:10)) { W.Last=V; continue; }
        if (W.Last.Equals(V,ESearchCase::CaseSensitive) && !Refresh) continue;
        W.Last = V;
        Changed(R,TEXT("state"),O->GetName(),P->GetName(),V,Refresh);
    }
    if (Refresh)
    {
        Note(TEXT("state"),TEXT("sampled_fields"),LexToString(Fields.Num()));
        bDiscover = true;
    }
    for (auto Weak : Abilities)
    {
        auto* C = Weak.Get();
        if (!C) continue;
        const FString Id = GetNameSafe(C->GetOwner())+TEXT(".")+C->GetName();
        Changed(R,TEXT("gas"),Id,TEXT("active_specs"),ActiveSpecs(C),Refresh);
        if (auto* Tags = Cast<IGameplayTagAssetInterface>(C))
        {
            FGameplayTagContainer Owned;
            Tags->GetOwnedGameplayTags(Owned);
            Changed(R,TEXT("gas"),Id,TEXT("owned_tags"),Owned.ToStringSimple().Left(512),Refresh);
        }
    }
}
}
