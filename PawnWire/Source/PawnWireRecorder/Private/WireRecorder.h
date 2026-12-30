// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "WireClip.h"
#include "WireProbes.h"
#include "Misc/OutputDevice.h"
#include "Misc/EngineVersionComparison.h"
#include "CaptureListener.h"
#include "UObject/StrongObjectPtr.h"

namespace PawnWire
{
struct FCatalog;
enum class EHistory : uint8 { Off, Lite, Full };

class FRecorder final : public FOutputDevice, public FObservationSink
{
    friend class ::UCaptureListener;
    friend struct FProbes;
    struct FTagSample { TWeakObjectPtr<APawn> Pawn; uint64 Token=0; int32 Bits=0; double Time=0; FString Value; };
    TMap<FString,FTagSample> TagSamples;
    struct FReportSample
    {
        TWeakObjectPtr<const AActor> Actor;
        TWeakObjectPtr<APawn> Pawn;
        uint64 Token=0;
        int64 Generation=0;
        double Written=0;
        FData Fields;
        FString Status;
        bool Partial=false;
        int64 LastTick=0;
        uint64 Block=0;
        int32 Index=INDEX_NONE;
    };
    struct FReportSeat
    {
        double Next=0;
        int32 Cursor=0, First=0;
        int64 Tick=-1;
        FString WorldId;
        TMap<FString,FReportSample> Samples;
    };
    TMap<FString,FReportSeat> ReportSeats;
    uint64 ReportFrame=MAX_uint64;
    int64 ReportGeneration=0;
    uint64 ReportBlock=0;
    bool TickReports=false, ReportGap=false, ReportActive=false;
    TSet<FString> SparseNames, SparseSeats;
    FString ReportScratch;
    struct FResolvedReport
    {
        const void* Resolver=nullptr;
        const AActor* Actor=nullptr;
        bool Ambiguous=false;
    };
    void SampleReport(const struct FCaptureReport&,const FResolvedReport&,FReportSeat&,APawn&,const FString&,int64,bool);
    FProbes Probes;
    TStrongObjectPtr<UCaptureListener> Listener;
    TWeakObjectPtr<ACharacter> Player;
    TWeakObjectPtr<APawn> CapturedBody;
    int64 Possession=0;
    TWeakObjectPtr<UAnimInstance> Anim;
    TWeakObjectPtr<UWorld> World;
    TArray<TWeakObjectPtr<UActorComponent>> Systems;
    TWeakObjectPtr<UPrimitiveComponent> Blocker;
    TArray<TSharedPtr<FChunk>> History;
    TSharedPtr<FChunk> Current;
    bool bSealRejected = false;
    // History controls retention only. All samplers use FullCapture().
    EHistory Mode = EHistory::Off;
    TSharedPtr<FClip> Manual;
    TArray<TSharedPtr<FClip>> Saving;
    FClipWriter Writer;
    TMap<FName,FVector> Held;
    FString Generation, Map;
    void Drop(FName Track, int32 Count = 1) override { Drop(Track, Count, TEXT("track_limit")); }
    void Drop(FName Track, int32 Count, FName Reason);
    double Begin = 0, LastLoss = 0, LastSample = 0, LastBind = 0, Ended = 0;
    int64 Tick = 0, Drops = 0;
    friend class FAlternatingContactsTest;
    struct FRecentContact
    {
        TWeakObjectPtr<UPrimitiveComponent> Part;
        FVector Normal;
        int32 Item, Index;
    };
    TArray<FRecentContact, TInlineAllocator<16>> RecentContacts;
    int32 FrameBudget = 0;
    FVector LastPos = FVector::ZeroVector, LastLook = FVector::ZeroVector;
    bool bHooks = false, bPaused = false;
    double Cost[256]{};
    int64 Samples = 0;
    double Peak = 0;
    struct FDiagnostic
    {
        FName Category;
        TCHAR Message[257]{};
        uint32 Count = 0;
        double First = 0, Last = 0;
        bool Error = false;
    };
    FCriticalSection Mutex;
    FDiagnostic Diagnostics[64];
    int32 NumDiagnostics = 0;
    std::atomic<int32> Overflow{0}, Ensures{0};
#if UE_VERSION_OLDER_THAN(5, 8, 0)
    SIZE_T LastEnsureCount=0;
    void CountEnsures();
#endif
    void Ensure(const ANSICHAR*,const ANSICHAR*,int32,const TCHAR*,const TCHAR*);
    void Script(const UObject* Context, const FFrame& Frame, const FBlueprintExceptionInfo& Info);
    void Drain();
    void Bind(ACharacter* Pawn);
    void Unbind();
    void Hooks(bool Enable);
    void Snapshot(UObject* Object, FName Reason, int64 Related = 0);
    void Effect(UActorComponent* Component, FName Kind);
    void Montage(UAnimMontage* Asset, FName Kind);
    void Contact(AActor* Other, const FHitResult& Hit);
    void Seal(double Now);
    void Close(double Now);
    void Clear();
    TSharedPtr<FClip> NewClip(double Start);
    void Complete(TSharedPtr<FClip> C, double End);
    FObservation Make(FName Track, FName Kind, FName Source) const;
    int32 Add(FObservation Row);
    int64 Mark(FName Name);
    void Evict(double Now);
public:
    void ObserveReports(APawn&,const FString&,const FString&,int64,bool) override;
    bool EveryTick() const { return TickReports; }
    void ResetReportSession();
    void EveryTick(bool Enable);
    FString ReportLabel() const;
    bool Selected(const FString& Key,bool Seat) const { return !(Seat ? SparseSeats : SparseNames).Contains(Key); }
    void SelectReport(const FString& Key,bool Seat,bool Enable);
    void SampleLocalFacts(APawn&,const FString&,const FString&,int64) override;
    void PeerCost(double Us)
    {
        Cost[Samples++ % 256]=Us;
        Peak=FMath::Max(Peak,Us);
    }
    bool FullCapture() const { return Recording() || Mode == EHistory::Full; }
    bool bTail = false;
    void SetKeys(bool Enable);
    TSet<FString> Removing;
    void RemoveClips(const TSet<FString>& Ids);
    void Button(FKey Key, bool Down, FName Source);
    void Axis(FKey Key, float Delta);
    bool PrivateInput() const { return PawnWire::PrivateInput(World.Get()); }
    void InputFocus(bool Private);
    TArray<FReceipt> Library;
    FString LastId, Message;
    int32 Pending = 0;
    virtual void Serialize(const TCHAR* V, ELogVerbosity::Type Verbosity, const FName& Category) override;
    virtual bool CanBeUsedOnAnyThread() const override { return true; }
    bool Enabled() const { return Mode != EHistory::Off || Manual.IsValid(); }
    bool Recording() const { return Manual.IsValid(); }
    bool InPlay() const { return World.IsValid(); }
    bool CanSave() const { return Mode != EHistory::Off && Current && Pending < 4; }
    FString Summary() const;
    void SetMode(EHistory New);
    void Toggle();
    bool Bookmark();
    void Save();
    void Enter(UWorld* W, const FString& Id, ACharacter* Pawn, int64 Frame);
    void Frame(ACharacter* Pawn, APlayerController* PC, const FCatalog& Catalog, int64 Frame);
    void BeginInputTick(int64 FrameNumber) override { Tick=FrameNumber; }
    void EnterBody(UWorld*,const FString&,APawn*,int64,bool) override;
    void BodyFrame(APawn&,APlayerController*,const FCatalog&,int64) override;
    void Signal(FName Name, FName Source, FName Action, int64 Frame, int64 Seq);
    void Update();
    void Leave();
    void Shutdown();
    void LoadLibrary();
    bool Share(const FString& Id, bool Grant, const FString& Note, const FString& Exclude);
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
    int64 TrialUsed() const { return Writer.Budget->Used.load(); }
    bool TrialClean() const { return Held.IsEmpty() && ReportSeats.IsEmpty() && !EveryTick() && !Recording() && !InPlay(); }
    int64 TrialPeak() const { return Writer.Budget->Peak.load(); }
    int64 TrialQueue() const { return Writer.Queued(); }
    void Smoke();
    void PawnTrial();
    FData Test(const FString& Command);
#endif
};
}
