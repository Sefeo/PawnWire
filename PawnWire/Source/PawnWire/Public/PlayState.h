// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once

#include "CoreMinimal.h"
#include "Dom/JsonObject.h"
#include "EnhancedPlayerInput.h"
#include "EnhancedActionKeyMapping.h"
#include "InputAction.h"
#include "Misc/EngineVersionComparison.h"
#include "GameFramework/Character.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "GameFramework/PlayerController.h"

namespace PawnWire
{
using FObject = TSharedPtr<FJsonObject>;
using FValues = TArray<TSharedPtr<FJsonValue>>;

inline FString Field(const FObject& Object, const TCHAR* Key)
{
    FString Value;
    if (Object->HasTypedField<EJson::String>(Key)) Object->TryGetStringField(Key, Value);
    return Value;
}

inline FObject Status(const FString& Code)
{
    auto Result = MakeShared<FJsonObject>();
    Result->SetStringField(TEXT("status"), Code);
    return Result;
}

inline FString Token() { return FGuid::NewGuid().ToString(EGuidFormats::Digits); }

// Game-thread only. Scope short references to this process and never recycle
// them across possession, travel, mapping rebuilds or weak-reference eviction.
inline FString LiveId(const TCHAR* Prefix)
{
    static const FString Session=Token().Left(8);
    static uint64 Serial=0;
    return FString::Printf(TEXT("%s%s-%llu"),Prefix,*Session,++Serial);
}

struct FBinding
{
    TWeakObjectPtr<const UInputAction> Asset;
    FString Handle;
    TArray<FKey> Keys;
    EInputActionValueType Type;
    int32 Components() const
    {
        return Type == EInputActionValueType::Axis3D ? 3 : Type == EInputActionValueType::Axis2D ? 2 : 1;
    }

    FObject Describe() const
    {
        auto Row = MakeShared<FJsonObject>();
        Row->SetStringField(TEXT("name"), Asset->GetName());
        Row->SetStringField(TEXT("handle"), Handle);
        Row->SetStringField(TEXT("type"), Type == EInputActionValueType::Boolean ? FString(TEXT("bool")) :
            FString::Printf(TEXT("axis%dd"), Components()));
        FValues Names;
        for (const auto& Key : Keys)
        {
            if (Names.Num() == 12) break;
            Names.Add(MakeShared<FJsonValueString>(Key.ToString()));
        }
        Row->SetArrayField(TEXT("keys"), Names);
        if (Names.Num() != Keys.Num()) Row->SetBoolField(TEXT("keys_truncated"), true);
        return Row;
    }
};

// Borrow the resolved list only until the next mapping rebuild. The context
// source list lacks per-player changes and cannot establish binding order.
#if UE_VERSION_OLDER_THAN(5, 8, 0) || (defined(PW_TEST_HOST) && PW_TEST_HOST)
inline TConstArrayView<const FEnhancedActionKeyMapping> LegacyMappings(const UEnhancedPlayerInput& Input)
{
    // 5.7 has no public view. Take the inherited getter's address where it
    // is accessible, then invoke the base member on the real player input.
    struct FMappingAccess : UEnhancedPlayerInput
    {
        static auto Getter() { return &FMappingAccess::GetEnhancedActionMappings; }
    };
    auto Getter = FMappingAccess::Getter();
    using FExpected = const TArray<FEnhancedActionKeyMapping>& (UEnhancedPlayerInput::*)() const;
    static_assert(std::is_same_v<decltype(Getter), FExpected>);
    return (Input.*Getter)();
}
#endif

inline TConstArrayView<const FEnhancedActionKeyMapping> ResolvedMappings(const UEnhancedPlayerInput* Input)
{
    if (!Input) return {};
#if UE_VERSION_OLDER_THAN(5, 8, 0)
    return LegacyMappings(*Input);
#else
    return Input->GetEnhancedActionMappingsView();
#endif
}

// The ordered mapping list is cheap to compare. Allocate fresh handles only
// for a new target or a new action, never as part of an ordinary read.
struct FCatalog
{
    struct FEntry
    {
        TWeakObjectPtr<const UInputAction> Asset;
        FKey Key;
        EInputActionValueType Type;
    };
    TArray<FEntry> Entries;
    TArray<FBinding> Actions;
    TSet<FName> AmbiguousNames;
    TWeakObjectPtr<UEnhancedPlayerInput> Owner;
    // A multiplayer seat keeps an action's handle through a respawn too.
    bool Stable = false;
    // Handles whose action a later mapping removed, so that a step can name it, or get it back.
    struct FRemoved
    {
        TWeakObjectPtr<const UInputAction> Asset;
        FName Name;
    };
    TMap<FString, FRemoved> Gone;

    bool Sync(UEnhancedPlayerInput* Input, bool Force)
    {
        const auto View = ResolvedMappings(Input);
        // New mappings on the same input object leave the surviving actions as they were.
        const bool Retarget = Force || Owner.Get() != Input;
        bool Changed = Retarget || Entries.Num() != View.Num();
        for (int32 I = 0; !Changed && I < View.Num(); ++I)
        {
            Changed = Entries[I].Asset.Get() != View[I].Action.Get() || Entries[I].Asset.IsStale() ||
                Entries[I].Key != View[I].Key || (View[I].Action && Entries[I].Type != View[I].Action->ValueType);
        }
        if (!Changed) return false;
        Owner = Input;
        if (Retarget || Gone.Num() > 64) Gone.Reset();
        Entries.Reset();
        const TArray<FBinding> Before = MoveTemp(Actions);
        Actions.Reset();
        AmbiguousNames.Reset();
        TSet<FName> Names;
        for (const auto& M : View)
        {
            const auto* Asset = M.Action.Get();
            Entries.Add(FEntry{Asset, M.Key, Asset ? Asset->ValueType : EInputActionValueType::Boolean});
            if (!Asset) continue;
            auto* B = Actions.FindByPredicate([Asset](const FBinding& Row) { return Row.Asset.Get() == Asset; });
            if (!B)
            {
                if (Names.Contains(Asset->GetFName())) AmbiguousNames.Add(Asset->GetFName());
                Names.Add(Asset->GetFName());
                const auto* Kept = Stable || !Retarget ? Before.FindByPredicate([Asset](const FBinding& Row) { return Row.Asset.Get() == Asset; }) : nullptr;
                FString Handle = Kept ? Kept->Handle : FString();
                // The same asset which comes back on the same input object, as after a menu, keeps its handle.
                for (auto It = Gone.CreateIterator(); Handle.IsEmpty() && It; ++It)
                {
                    if (It->Value.Asset.Get() != Asset) continue;
                    Handle = It->Key;
                    It.RemoveCurrent();
                }
                B = &Actions.Add_GetRef(FBinding{Asset, Handle.IsEmpty() ? LiveId(TEXT("a")) : Handle, {}, Asset->ValueType});
            }
            B->Keys.AddUnique(M.Key);
        }
        if (!Retarget)
            for (const auto& Old : Before)
                if (Old.Asset.IsValid() && !Actions.ContainsByPredicate([&](const FBinding& Row) { return Row.Handle == Old.Handle; }))
                    Gone.Add(Old.Handle, FRemoved{Old.Asset, Old.Asset->GetFName()});
        return true;
    }
};

PAWNWIRE_API bool ReadPawnVelocity(const APawn& Pawn,FVector& Out);

struct FSample
{
    // What the possessed pawn allows. Anything without one has no position, and only a Character has a floor state.
    FVector Pos=FVector::ZeroVector;
    FVector Velocity=FVector::ZeroVector;
    bool Grounded=false;
    bool Falling=false;
    bool Placed=false, Walks=false, HasVelocity=false;

    static bool NeedsVelocity(const FString& Key)
    {
        return Key==TEXT("velocity") || Key==TEXT("speed") || Key==TEXT("vx") || Key==TEXT("vy") || Key==TEXT("vz");
    }

    explicit FSample(const APawn* Pawn)
    {
        if (!Pawn) return;
        Placed=true;
        Pos=Pawn->GetActorLocation();
        HasVelocity=ReadPawnVelocity(*Pawn,Velocity);
        const auto* Character=Cast<ACharacter>(Pawn);
        if (const auto* Movement=Character ? Character->GetCharacterMovement() : nullptr)
        {
            Walks=true;
            Grounded=Movement->IsMovingOnGround();
            Falling=Movement->IsFalling();
        }
    }

    bool Get(const FString& Key, double& Out) const
    {
        if (!Placed || (!HasVelocity && NeedsVelocity(Key))) return false;
        if (Key == TEXT("grounded") && Walks) Out = Grounded;
        else if (Key == TEXT("falling") && Walks) Out = Falling;
        else if (Key == TEXT("speed")) Out = Velocity.Size();
        else if (Key == TEXT("x")) Out = Pos.X;
        else if (Key == TEXT("y")) Out = Pos.Y;
        else if (Key == TEXT("z")) Out = Pos.Z;
        else if (Key == TEXT("vx")) Out = Velocity.X;
        else if (Key == TEXT("vy")) Out = Velocity.Y;
        else if (Key == TEXT("vz")) Out = Velocity.Z;
        else return false;
        return true;
    }

    static void Vector(const FObject& R, const FString& Key, const FVector& V)
    {
        R->SetArrayField(Key, {MakeShared<FJsonValueNumber>(V.X), MakeShared<FJsonValueNumber>(V.Y),
                               MakeShared<FJsonValueNumber>(V.Z)});
    }

    bool Write(const FObject& R, const FString& Key) const
    {
        double V = 0;
        if (Key == TEXT("pos") && Placed) Vector(R, Key, Pos);
        else if (Key == TEXT("velocity") && HasVelocity) Vector(R, Key, Velocity);
        else if (Key == TEXT("grounded") && Walks) R->SetBoolField(Key, Grounded);
        else if (Key == TEXT("falling") && Walks) R->SetBoolField(Key, Falling);
        else if (Get(Key, V)) R->SetNumberField(Key, V);
        else return false;
        return true;
    }
};

struct FCondition
{
    FString Key, Op;
    double Threshold = 0;
    bool Parse(const FObject& Q, const FSample& State)
    {
        Key = Field(Q, TEXT("field"));
        Op = Field(Q, TEXT("cmp"));
        double Ignore;
        return State.Get(Key, Ignore) && Q->HasTypedField<EJson::Number>(TEXT("threshold")) &&
            Q->TryGetNumberField(TEXT("threshold"), Threshold) && FMath::IsFinite(Threshold) &&
            (Op == TEXT("=") || Op == TEXT("!=") || Op == TEXT(">") || Op == TEXT("<") ||
             Op == TEXT(">=") || Op == TEXT("<="));
    }

    bool Match(const FSample& State, double& V) const
    {
        if (!State.Get(Key, V)) return false;
        if (Op == TEXT("=")) return V == Threshold;
        if (Op == TEXT("!=")) return V != Threshold;
        if (Op == TEXT(">")) return V > Threshold;
        if (Op == TEXT("<")) return V < Threshold;
        if (Op == TEXT(">=")) return V >= Threshold;
        return V <= Threshold;
    }
};
}
