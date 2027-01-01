// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "PawnWireAdapter.h"
#include "PlayState.h"

namespace PawnWire
{
struct FObservationSink;
struct PAWNWIRE_API FAdapters
{
    TWeakObjectPtr<UWorld> World;
    FString Generation, Target;
    FObservationSink* Recorder=nullptr;
    TSet<FString> Requested;
    int64 Tick=0;
    TMap<FString,FDetach> Cleanup;
    TMap<FString,uint64> Subscriptions;
    TMap<FString,FString> Last;
    TMap<FString,FObject> State;
    TArray<FObject> Events;
    TArray<uint64> Files;
    TArray<FString> Errors;
    static const TMap<uint64,FCapability>& Capabilities();
    static const FCapability* ResolveCapability(const FString&);
    static uint64 CurrentRevision();
    static TArray<FString> Refused();    // One line for each adapter module or capability that was refused.
    static UObject* PropertySubject(UWorld&,const FString&,const FString&);
    uint64 CaptureEpoch=0;
    uint64 Epoch=0, Frame=0, Sequence=0, Revision=0;
    int Calls=0, Published=0;
    bool Lost=false, Recording=false, Armed=false;
    static FDetach ObservePeer(UWorld& W,const FString& Name,FPublish Publish);
    void Load();
    void Stop();
    void Reset();
    void Sync(UWorld*,const FString&,const FString&,FObservationSink&,bool);
    void Publish(const FString&,FObject,bool=false,FObject={},bool=false);
    void Limits();
};
}
