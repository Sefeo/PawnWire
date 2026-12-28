// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "CoreMinimal.h"
#include "Dom/JsonObject.h"

class UMeshComponent;

// The version of this header. It is compiled into every adapter, so an adapter from another version is
// refused by name until its project is rebuilt. Adapter code can test it: #if PAWNWIRE_ADAPTER_VERSION >= 2
// Raise it with every change to a structure or function type below. All version numbers: WireVersions.h.
#define PAWNWIRE_ADAPTER_VERSION 1

namespace PawnWire
{
// All calls are game-thread only. Return an empty cleanup function if binding failed.
// The bridge calls cleanup before detaching. Capture world objects weakly in it.
using FFields = TSharedPtr<FJsonObject>;
using FPublish = TFunction<void(FFields)>;
using FDetach = TFunction<void()>;
using FSubscribe = TFunction<FDetach(UWorld&, FPublish)>;
using FQuery = TFunction<FFields(UWorld&, const FFields&)>;

// Optional identity for a standalone local fact. Resolve the exact subject of
// the validated sample on the game thread. Leave empty when none is selected.
struct FSubject
{
    TWeakObjectPtr<AActor> Actor;
    TWeakObjectPtr<UMeshComponent> Mesh;
};
using FResolveSubject = TFunction<FSubject(UWorld&, const FJsonObject& Sample)>;

struct FCapability
{
    FString Name;                         // project.feature.name
    FString Kind;                         // event, fact or action
    FString Meaning;
    FString Fields;                       // e.g. "attempt:number,result:string"
    FString Args;                         // same syntax, also supports bool
    FString Mapping;                      // existing Enhanced Input asset name
    FQuery Query;
    FSubscribe Subscribe;
    int32 Version = 1;
    bool bMultiplayer = false;             // opt in only for providers scoped to the supplied world
    TMap<FString,FName> CaptureTags;         // PawnTags only, sampled on the local pawn in Full capture
    bool bRecordLocal = false;            // opt-in argument-free local fact, Full capture only
    FString Binding;                     // stable description for detailed discovery
    FResolveSubject ResolveSubject;       // never invoked by recording, waits or peer queries

};

uint64 RegisterCapability(FCapability Capability);
PAWNWIRE_API void UnregisterCapability(uint64 Token);

// Exploratory, live-only unless explicitly bound for capture. No arguments, subscription
// or assertion binding. Return null for an unsupported actor or missing state.
// Providers must be bounded, read-only and reviewed, including all callees.
using FActorReport = TFunction<FFields(const AActor&)>;
uint64 RegisterReport(FString Name, FActorReport Read);
// Optional native class name for discovery only. The callback still checks the actor.
uint64 RegisterReport(FString Name, FActorReport Read, FString ActorClass);
// Full capture only. Both calls must be pure and bounded. Resolve only in the supplied world.
using FReportTarget = TFunction<const AActor*(const UWorld&, bool& bAmbiguous)>;
uint64 RegisterCaptureReport(FString Name, FActorReport Read, FString ActorClass, FReportTarget Target);
// Pass the same resolver object to explicitly share its result within one seat's observation.
using FSharedReportTarget = TSharedPtr<const FReportTarget>;
uint64 RegisterSharedCaptureReport(FString Name, FActorReport Read, FString ActorClass, FSharedReportTarget Target);
PAWNWIRE_API void UnregisterReport(uint64 Token);

// Up to seven output-name / actor-tag pairs plus the current pawn name.
FCapability PawnTags(FString Name, FString Meaning, TMap<FString,FString> Tags);

// How the functions above reach PawnWire. Do not call these directly, and never change their names or
// parameters: Unreal closes the whole editor when a module misses an imported function. The version comes
// first and everything else as an address, so another version is refused before its structures are read.
struct FReport
{
    FString Name;
    FActorReport Read;
    FString ActorClass;
    bool bCapture = false;
    FSharedReportTarget Target;
};
PAWNWIRE_API uint64 AddCapability(int32 Header, FCapability* Capability);
PAWNWIRE_API uint64 AddReport(int32 Header, FReport* Report);
PAWNWIRE_API void FillPawnTags(int32 Header, FCapability* Out, FString* Name, FString* Meaning, TMap<FString,FString>* Tags);

inline uint64 RegisterCapability(FCapability Capability) { return AddCapability(PAWNWIRE_ADAPTER_VERSION, &Capability); }
inline uint64 RegisterReport(FString Name, FActorReport Read, FString ActorClass)
{
    FReport Report{MoveTemp(Name), MoveTemp(Read), MoveTemp(ActorClass)};
    return AddReport(PAWNWIRE_ADAPTER_VERSION, &Report);
}
inline uint64 RegisterReport(FString Name, FActorReport Read) { return RegisterReport(MoveTemp(Name), MoveTemp(Read), {}); }
inline uint64 RegisterSharedCaptureReport(FString Name, FActorReport Read, FString ActorClass, FSharedReportTarget Target)
{
    FReport Report{MoveTemp(Name), MoveTemp(Read), MoveTemp(ActorClass), true, MoveTemp(Target)};
    return AddReport(PAWNWIRE_ADAPTER_VERSION, &Report);
}
inline uint64 RegisterCaptureReport(FString Name, FActorReport Read, FString ActorClass, FReportTarget Target)
{
    return RegisterSharedCaptureReport(MoveTemp(Name), MoveTemp(Read), MoveTemp(ActorClass), MakeShared<FReportTarget>(MoveTemp(Target)));
}
inline FCapability PawnTags(FString Name, FString Meaning, TMap<FString,FString> Tags)
{
    FCapability Capability;
    FillPawnTags(PAWNWIRE_ADAPTER_VERSION, &Capability, &Name, &Meaning, &Tags);
    return Capability;
}

struct FRegistrations
{
    FRegistrations() = default;
    FRegistrations(const FRegistrations&) = delete;
    FRegistrations& operator=(const FRegistrations&) = delete;
    bool Add(FCapability C)
    {
        if (uint64 Token = RegisterCapability(MoveTemp(C))) { Tokens.Add(Token); return true; }
        return false;
    }
    bool AddReport(FString Name, FActorReport Read, FString ActorClass = {})
    {
        if (uint64 Token = RegisterReport(MoveTemp(Name), MoveTemp(Read), MoveTemp(ActorClass))) { Reports.Add(Token); return true; }
        return false;
    }
    bool AddCaptureReport(FString Name, FActorReport Read, FString ActorClass, FReportTarget Target)
    {
        if (!Target) return false;
        if (uint64 Token = RegisterCaptureReport(MoveTemp(Name), MoveTemp(Read), MoveTemp(ActorClass), MoveTemp(Target)))
        {
            Reports.Add(Token);
            return true;
        }
        return false;
    }
    bool AddSharedCaptureReport(FString Name, FActorReport Read, FString ActorClass, FSharedReportTarget Target)
    {
        if (uint64 Token = RegisterSharedCaptureReport(MoveTemp(Name), MoveTemp(Read), MoveTemp(ActorClass), MoveTemp(Target)))
        {
            Reports.Add(Token);
            return true;
        }
        return false;
    }
    void Reset()
    {
        for (uint64 Token : Reports) UnregisterReport(Token);
        Reports.Reset();
        for (uint64 Token : Tokens) UnregisterCapability(Token);
        Tokens.Reset();
    }
private:
    TArray<uint64> Reports;
    TArray<uint64> Tokens;
};
}
