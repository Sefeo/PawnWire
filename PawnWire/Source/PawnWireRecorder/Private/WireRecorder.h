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
namespace Recovery { class FReview; }
struct FCatalog;
enum class EHistory : uint8 { Off, Lite, Full, Custom };
enum class EPlayEvent : uint8 { Starting, Ending, Ended };

// Track details are stable file values. UI labels are independent of persistence.
struct FHistoryOption
{
    const TCHAR* Track;
    const TCHAR* Label;
    const TCHAR* Lite;
    const TCHAR* Full;
};
inline constexpr FHistoryOption HistoryOptions[]={
    {TEXT("motion"),TEXT("Movement & view"),TEXT("sampled"),TEXT("tick")},
    {TEXT("input"),TEXT("Mapped presses"),TEXT("on"),TEXT("on")},
    {TEXT("actions"),TEXT("Action values"),TEXT("on"),TEXT("on")},
    {TEXT("aim"),TEXT("Aim"),TEXT("edge"),TEXT("follow")},
    {TEXT("peers"),TEXT("Peer movement"),TEXT("on"),TEXT("on")},
    {TEXT("peer_input"),TEXT("Peer actions"),TEXT("on"),TEXT("on")},
    {TEXT("contacts"),TEXT("Player collisions"),TEXT("on"),TEXT("on")},
    {TEXT("objects"),TEXT("Object snapshots"),TEXT("on"),TEXT("on")},
    {TEXT("environment"),TEXT("Environment"),TEXT("basic"),TEXT("overlaps")},
    {TEXT("actors"),TEXT("Nearby actors"),TEXT("sampled"),TEXT("detailed")},
    {TEXT("state"),TEXT("Gameplay state"),TEXT("basic"),TEXT("detailed")},
    {TEXT("gas"),TEXT("Abilities & tags"),TEXT("on"),TEXT("on")},
    {TEXT("adapters"),TEXT("Project reports"),TEXT("events"),TEXT("samples")},
    {TEXT("anim"),TEXT("Animation"),TEXT("on"),TEXT("on")},
    {TEXT("fx"),TEXT("Effects"),TEXT("standard"),TEXT("detailed")},
    {TEXT("visuals"),TEXT("Visual changes"),TEXT("off"),TEXT("on")},
    {TEXT("diagnostics"),TEXT("Diagnostics"),TEXT("on"),TEXT("on")}
};
struct FHistoryProfile
{
    TMap<FName,FString> Values;
    explicit FHistoryProfile(bool Full=false)
    {
        for (const auto& O:HistoryOptions) Values.Add(O.Track,Full ? O.Full : O.Lite);
    }
    bool Valid() const
    {
        bool Any=false;
        for (const auto& O:HistoryOptions)
        {
            const auto* V=Values.Find(O.Track);
            if (!V) return false;
            if (V->Equals(TEXT("off"),ESearchCase::CaseSensitive)) continue;
            if (!V->Equals(O.Lite,ESearchCase::CaseSensitive) && !V->Equals(O.Full,ESearchCase::CaseSensitive)) return false;
            Any=true;
        }
        return Any;
    }
};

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
    TUniquePtr<FProbes> FullProbes;
    void FlushProbes(FName Reason);
    void StartFullView();
    void StopFullView();
    void PrepareEvidence() override;
    void ScanEffects(FProbes& View,ACharacter* Pawn);
    int32 ManualFrameBudget=0;
    TStrongObjectPtr<UCaptureListener> Listener;
    TWeakObjectPtr<ACharacter> Player;
    TWeakObjectPtr<APawn> CapturedBody;
    int64 Possession=0;
    TWeakObjectPtr<UAnimInstance> Anim;
    TWeakObjectPtr<UWorld> World;
    TArray<TWeakObjectPtr<UActorComponent>> Systems;
    TWeakObjectPtr<UPrimitiveComponent> Blocker;
    TArray<TSharedPtr<FChunk>> History;
    TArray<TSharedPtr<FChunk>> Packing;    // Sealed, and charged for their raw rows until the writer has packed them.
    TSharedPtr<FChunk> Current;
    bool bSealRejected = false;
    // Retains controls track admission. Detailed selects sampling detail per track.
    EHistory Mode = EHistory::Off;
    FHistoryProfile Profile;
    FData LastNetwork;
    mutable int64 CachedSamples=-1;
    mutable double CachedP95=0;
    friend class FToolbar;
    std::atomic<bool> DiagnosticsEnabled{true};
    TSharedPtr<FClip> Manual;
    TArray<TSharedPtr<FClip>> Saving;
    FClipWriter Writer;
    bool ProtectHistory=false;      // The user's choice, kept while history is Off. Never stored, so every editor starts without it.
    TSharedPtr<Recent::FRing> Ring;
    TArray<TSharedPtr<Recent::FRing>> Retiring;      // No longer written. Each is deleted, or left to the user.
    uint32 Play=0;
    bool PlayEnding=false,PlayOver=false;
    void CloseRing();
    void Abandon(TSharedPtr<Recent::FRing> Old);
    void TickClosing(double Now);
    void FinishClosing();
    bool Critical() const;
    void ResetProtection();
    void ProtectSeal(double Now,bool Skip);
    TSharedPtr<Recovery::FReview> Reopening;   // Interrupted recordings. Unset where no panel can show them.
    TMap<FName,FVector> Held;
    FString Generation, Map;
    void Drop(FName Track, int32 Count = 1) override { Drop(Track, Count, TEXT("track_limit")); }
    void Drop(FName Track, int32 Count, FName Reason, ECaptureView View=ECaptureView::Both);
    double SaveCutoff = 0;
    double LastActionConflict=0;
    FName LastConflictName;
    double Begin = 0, LastLoss = 0, LastSample = 0, LastBind = 0, Ended = 0;
    int64 Tick = 0, Drops = 0;
    friend class FAlternatingContactsTest;
    friend class FClipPanelTest;
    friend struct FRecorderTrial;
    struct FRecentContact
    {
        TWeakObjectPtr<UPrimitiveComponent> Part;
        FVector Normal;
        int32 Item, Index;
    };
    TArray<FRecentContact, TInlineAllocator<16>> RecentContacts;
    int32 StoreObservation(FObservation Row);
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
    void DetachDiagnostics();
    void StopCapture(bool Objects);
    void TakeNotices(bool Closing);
    void TakeReceipts(bool Closing);
    void Snapshot(UObject* Object, FName Reason, int64 Related = 0);
    void Effect(UActorComponent* Component, FName Kind, ECaptureView View=ECaptureView::Both);
    void Montage(UAnimMontage* Asset, FName Kind);
    void Contact(AActor* Other, const FHitResult& Hit);
    void ContactAt(AActor* Other, const FHitResult& Hit,double Now);
    void ObserveActions(const FCatalog& Catalog);
    int32 HistorySeconds=30;
    double PressureFloor=0;
    FString Pressure;
    void Seal(double Now,double CutClock=0);
    void Settle();
    double SealUs=0;    // Time spent sealing since the last sample. The next sample includes it.
    void Sample(double Us)
    {
        Us+=SealUs;
        SealUs=0;
        Cost[Samples++ % 256]=Us;
        Peak=FMath::Max(Peak,Us);
    }
    void Close(double Now);
    void EndManual();
    void Clear();
    TSharedPtr<FClip> SnapshotClip(double Start);
    TSharedPtr<FClip> NewClip(double Start);
    void Complete(TSharedPtr<FClip> C, double End);
    FObservation Make(FName Track, FName Kind, FName Source) const;
    int32 Add(FObservation Row);
    int64 Mark(FName Name);
    void Evict(double Now);
public:
    bool HasStoredProfile=false;
    void LoadPreferences();
    int32 Seconds() const {return HistorySeconds;}
    // A copy of recent history on disk, for an editor which does not reach the end of Play.
    bool Protecting() const { return ProtectHistory; }
    bool CanProtect() const;
    bool Copies() const { return ProtectHistory && Mode!=EHistory::Off; }   // Off writes nothing.
    bool SetProtection(bool Enable);
    FString ProtectionNote() const;
    FString ProtectionStatus() const;
    double DiskAge() const;         // Only with a Ring.
    void ReportPlay(EPlayEvent Event);
    void SetSeconds(int32 Value);
    double Kept() const;
    FString Reason() const;
    int64 WindowDrops(bool* AtMost=nullptr) const;
    FString Statistics(bool Detailed,FString* CompactLine=nullptr) const;
    double BudgetMiB() const {return Writer.Budget->Used.load()/1048576.;}
    bool Locked() const {return Recording() || !Saving.IsEmpty();}
    FString LastSuccess,Failure;
    TArray<FString> Alerts;
    int32 OlderAlerts=0, Refusals=0;
    FString Refusal;
    void RefuseSave(const FString& Reason);
    uint64 AlertRevision=0;
    void Warn(const FString& Warning);
    void DismissWarning();
    void ObserveReports(APawn&,const FString&,const FString&,int64,bool) override;
    bool EveryTick() const { return TickReports; }
    void ResetReportSession();
    void EveryTick(bool Enable);
    FString ReportLabel() const;
    bool Selected(const FString& Key,bool Seat) const { return !(Seat ? SparseSeats : SparseNames).Contains(Key); }
    void SelectReport(const FString& Key,bool Seat,bool Enable);
    void SampleLocalFacts(APawn&,const FString&,const FString&,int64) override;
    void PeerCost(double Us) { Sample(Us); }
    EHistory HistoryMode() const {return Mode;}
    const FHistoryProfile& Custom() const {return Profile;}
    void ApplyProfile(const FHistoryProfile& New);
    bool Retains(FName Track) const override;
    bool FullCapture() const { return Mode==EHistory::Full || (Recording() && Mode!=EHistory::Custom); }
    bool Detailed(FName Track) const;
    bool bTail = false;
    void SetKeys(bool Enable);
    TSet<FString> Removing;
    void RemoveClips(const TSet<FString>& Ids);
    void Button(FKey Key, bool Down, FName Source);
    void Axis(FKey Key, float Delta);
    bool PrivateInput() const { return PawnWire::PrivateInput(World.Get()); }
    void InputFocus(bool Private);
    uint64 LibraryRevision=0;
    TArray<FReceipt> Library;
    FString LastId, Message;
    int32 Pending = 0;
    virtual void Serialize(const TCHAR* V, ELogVerbosity::Type Verbosity, const FName& Category) override;
    virtual bool CanBeUsedOnAnyThread() const override { return true; }
    bool Enabled() const { return Mode != EHistory::Off || Manual.IsValid(); }
    bool Recording() const { return Manual.IsValid(); }
    bool InPlay() const { return World.IsValid(); }
    bool CanSave() const { return Mode != EHistory::Off && Current && Pending < 4; }
    FString Summary() const
    {
        bool AtMost=false;
        const int64 Lost=WindowDrops(&AtMost);
        return Summary(Lost,AtMost);
    }
    FString Summary(int64 Lost,bool AtMost) const;
    void SetMode(EHistory New);
    void Toggle();
    bool Bookmark();
    void Save();
    void Enter(UWorld* W, const FString& Id, ACharacter* Pawn, int64 Frame);
    void Frame(ACharacter* Pawn, APlayerController* PC, const FCatalog& Catalog, int64 Frame);
    void BeginInputTick(int64 FrameNumber) override { Tick=FrameNumber; }
    void EnterBody(UWorld*,const FString&,APawn*,int64,bool) override;
    void Remapped() override;
    void BodyFrame(APawn&,APlayerController*,const FCatalog&,int64) override;
    void Signal(FName Name, FName Source, FName Action, int64 Frame, int64 Seq);
    void Update();
    void Leave();
    void Shutdown();
    static TArray<FReceipt> ReadLibrary();
    void LoadLibrary() { Library=ReadLibrary(); }
    bool Share(const FString& Id, bool Grant, const FString& Note, const FString& Exclude);
    void FindInterrupted();     // Starts looking for interrupted recordings, on another thread.
    Recovery::FReview* Interrupted() const { return Reopening.Get(); }
#if WITH_DEV_AUTOMATION_TESTS && PW_TEST_HOST
    int64 TrialUsed() const { return Writer.Budget->Used.load(); }
    bool TrialClean() const { return Held.IsEmpty() && ReportSeats.IsEmpty() && !EveryTick() && !Recording() && !InPlay(); }
    int64 TrialPeak() const { return Writer.Budget->Peak.load(); }
    int64 TrialQueue() const { return Writer.Queued(); }
    void TrialWriteFault(int32 Kind) { Writer.TrialWriteFault(Kind); }
    bool TrialPacking() const { return !Packing.IsEmpty(); }    // Until then a cleared block still holds credit.
    static bool FirstInputFX(ACharacter* Pawn,bool Capture);
    void RecoveryTrial();
    void KillRecord();
    bool ProbeCritical=false;
    FString TrialCopy() const;      // The folder of the copy on disk, once it holds a block.
    FString TrialSafety() const;
    bool TrialHistoryPending() const { return Writer.TrialEncoding(); }
    bool ProbeHold=false;           // The cost trial's off side: no block goes to the copy on disk.
    bool ProbeErrors=false, ProbeUrgent=false, ProbeHeld=false;
    double ProbeInterval=2;
    TArray<double> ProbeExtras;
    int32 ProbeSeal=0;
    void Smoke();
    void PawnTrial();
    FData Test(const FString& Command);
#endif
};
}
