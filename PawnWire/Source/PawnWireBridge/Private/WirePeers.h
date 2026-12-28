// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "WireRoster.h"
#include "WireRetired.h"
#include "Engine/NetDriver.h"
#include "WireVerification.h"
#include "StatePath.h"

namespace PawnWire
{
struct FPeers : FRoster
{
    // A state path as one machine reads it, such as @c1/pawn(@c2):Health.
    struct FPeerPath
    {
        enum class ESubject : uint8 { Pawn, PlayerState, GameState, GameMode, Actor };
        FString Key, Machine, Rest;    // Key is Machine/Rest.
        FString Seat;                  // The player of pawn(@cN) and ps(@cN).
        ESubject Subject=ESubject::Actor;
        FStatePath Parsed;             // Never bound.
    };
    struct FStatePoint { double Ms=0; FStateValue Value; bool Met=false; FString Object; };
    // What one machine showed at one path: a point for each change seen at the end of its tick.
    struct FSeries
    {
        FString Id;                    // The check that asked, empty for the server's copy kept to explain.
        FPeerPath Path;
        FStateCondition Condition;     // Empty Op for none. Its own path is not used.
        FStatePath Bound;              // The path on the object the machine has now.
        TWeakObjectPtr<UObject> Object, Server;    // The subject here and on the server.
        TWeakObjectPtr<UActorComponent> Part;
        double NextSearch=0;
        FString Searched;
        TArray<FStatePoint> Points;
        bool Truncated=false;
        double LastSample=-1;
        bool Hidden=false;             // The server's copy, which no check asked for.
    };
    static constexpr int32 MaxSeries=32, MaxPoints=32, MaxPointsTotal=200;
    TArray<FSeries> Sampled;       // The state paths of the run.
    int32 PointCount=0;
    bool Comparing=false;              // A run that only watches state.

    // Every player and object is matched across machines by network identity, never by name or distance.
    UObject* Counterpart(FNode& Server,FNode& View,UObject* Object);
    UActorComponent* ViewPart(FNode& View,UObject* Mine,UObject* Theirs,const FString& Name,bool& Missing);
    FString ParsePath(const FString& Text,const FString& Default,FPeerPath& Out);
    FStateSubject ServerSubject(const FPeerPath& Path);
    FStateSubject ViewSubject(FNode& View,const FStateSubject& Server,const FPeerPath& Path);
    FString Preflight(FSeries& Series,const FObject& Help);
    void Look(FSeries& Series,double Ms);
    bool AddSeries(TArray<FSeries>& Into,FSeries&& Series);    // Adds the server's copy with it.
    FObject Explain(const FSeries& View,TArray<FSeries>& All);
    void ReportState(TArray<FSeries>& Series,const FObject& Into);
    FObject ReadState(const FObject& Q);
    void Watch(FNode& Node,double Ms);    // The series of the machine which just ticked.
    // A dropped call names a client's copy. This adds the server's name for it, which paths use.
    void NameDropped(const FObject& Holder);
    // The state paths of a plan or a comparison. Empty when all are well formed.
    FString ReadPaths(const FObject& Q,TArray<FSeries>& Out,const FObject& Help);

    struct FLane
    {
        FString Seat;
        TWeakObjectPtr<const UInputAction> Action;
        FVector Value=FVector::ZeroVector;
        int32 Left=0, Previous=INDEX_NONE;
        double Offset=0, First=-1;
        double HoldSeconds=0, FirstSim=0, PreviousSim=0, MaxStep=0;
        int32 ActionTicks=0;
        bool Injected=false;
        TWeakObjectPtr<UPlayerInput> Raw;
        TWeakObjectPtr<UGameViewportClient> View;
        FString Mapping;    // The mappings this step relies on, as they were at submission.
        bool Routed=false;  // Raw input, not an Enhanced Input action.
        bool Started=false, Deferred=false;
        FKey Key;
        struct FSegment { float X=0,Y=0; int32 Ticks=0; };
        TArray<FSegment> Stroke;
        int32 Segment=0, Duration=0, Observed=0;
        double PressedAt=-1;
        bool Down=false, Releasing=false, Wait=false;
        TSharedPtr<FSeries> Until;     // A wait for state, which sends nothing.
        double Within=0;               // Its limit in ms.
        TWeakObjectPtr<UObject> Waited;    // The pawn the wait began on.
        bool Uses(const FKey& K) const;
        bool Release();
        FString Prepare(const FObject& Step,FNode& Node);
        FString Send(double Now,double Origin,float Dt);
        FString Observe(double Now,double Origin);
        FObject Receipt;
    };
    TArray<FLane> Lanes;
    // A player a plan drives. The lanes of one seat share this.
    struct FDriven
    {
        FString Seat;
        TWeakObjectPtr<APawn> Pawn;
        TWeakObjectPtr<APlayerController> Controller;
        bool Follow=false, Away=false;
    };
    TArray<FDriven> Driven;
    // One pawn's part of a track. A death or respawn ends it, so two pawns are never compared.
    struct FSpan { double From=0, Gone=-1; FString Pawn; FVector Last=FVector::ZeroVector; TWeakObjectPtr<APawn> Actor; };
    struct FTrack { FString View, Owner; TArray<FSpan> Spans; };
    // Positions along a run, as numbers, so that a long case fits.
    struct FTraceData
    {
        TArray<FTrack> Tracks;
        TArray<double> Ms;
        TArray<FVector> At;     // One per track for every entry of Ms.
        TBitArray<> Have;       // Whether that position was there to read.
        int32 Capacity=0;
    };
    static constexpr int64 TraceBytes=1024*1024;    // For all players of one run together.
    TSharedPtr<FTraceData> Paths;
    TMap<FString,TSharedPtr<FTraceData>> KeptPaths;
    TArray<FString> KeptOrder;
    TArray<FString> Observed;                       // Peers with an event subscription.
    TFunction<bool()> SeparateProcess;              // Set by the Bridge, which can ask the editor.
    FString Id;
    uint64 StartFrame=0;
    double Start=0, Deadline=0, Tail=0, Joined=-1, Skew=0, Late=0;
    FObject Result;
    FValues Trace, Events;
    FString ScanView, ScanOwner, ScanClass;
    TWeakObjectPtr<AActor> Scanned;
    double LastScan=0;
    bool Passive=false, Bound=false;
    TArray<TFunction<void()>> Detach;
    bool Lost=false;
    double SampleTime=0;
    bool Trial=false;
    TSet<FString> PendingViews;
    TMap<FString,FObject> Results;
    TMap<FString,FString> Requests;
    TArray<FString> Order;
    FRetired Retired;
    TUniquePtr<FRunDiagnostics> Diagnostics;
    const FErrorHistory* ErrorHistory=nullptr;
    bool Active=false;
#if DO_ENABLE_NET_TEST
    struct FRestore
    {
        TWeakObjectPtr<UNetDriver> Driver;
        FPacketSimulationSettings Previous, Applied;
    };
    TArray<FRestore> Restore;
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
    TOptional<FRestore> TestConflict;
#endif
#endif
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
    FObject TestLagConflict(bool Edit);
#endif
    FObject Snapshot(FNode& View,FNode& Owner);
    FObject Describe(bool Drive,bool Setup);
    FObject Request(const FObject& Q,bool Drive,bool Setup);
    void Before(UWorld* W,bool Connected);
    void After(UWorld* W,FObservationSink& Recorder);
    void Stop(const FString& Reason);
    void Sample();
    FString Configure(const FObject& Q,bool Allowed);
    bool Ready();
    bool Joining();
    FString Blocked(bool Running);      // Why nobody can be driven. Empty when somebody can.
    FString Reason(FNode& N);           // Why this seat cannot be driven. Empty when it can.
    FString Signature(const FNode& N,const FLane& L) const;
    FDriven* DrivenSeat(const FString& Seat);
    void Check();                       // Does each driven player still have what its lanes were given?
    void Waits(FNode& N,double Now);    // The state waits that the machine which just ticked can answer.
    void CutStep(const FString& Seat,const FString& Why);
    void EndSeat(const FString& Seat,const FString& Why);
    static FValues TraceRows(const FTraceData& Data,int32 From,int32 Count);
    static int32 TraceRowBytes(const FTraceData& Data) { return 24+80*Data.Tracks.Num(); }
    void KeepTrace();
};
}
