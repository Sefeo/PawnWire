// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "WireObservation.h"
#include "WireVersions.h"
#if PW_TEST_HOST
#include "HAL/LowLevelMemTracker.h"
namespace PawnWire
{
// Exclusive wall time. Attribute nested work once, on the thread doing it.
struct FTrialSpan
{
    enum EKind { World, Sampling, Reports, SavePrep, Worker, Serialization, Count };
    inline static std::atomic<uint64> Cycles[Count]{};
    inline static thread_local FTrialSpan* Parent = nullptr;
    FTrialSpan* Outer = Parent;
    EKind Kind;
    uint64 Start = FPlatformTime::Cycles64(), Nested = 0;
    explicit FTrialSpan(EKind In) : Kind(In) { Parent=this; }
    ~FTrialSpan()
    {
        const uint64 Duration=FPlatformTime::Cycles64()-Start;
        Cycles[Kind].fetch_add(Duration-Nested,std::memory_order_relaxed);
        Parent=Outer;
        if (Outer) Outer->Nested+=Duration;
    }
};
}
#define PW_SPAN(Kind) PawnWire::FTrialSpan TrialScope(PawnWire::FTrialSpan::Kind)
#define PW_RECORDER_MEMORY() LLM_SCOPE_BYNAME(TEXT("PawnWireCapture"))
#else
#define PW_RECORDER_MEMORY()
#define PW_SPAN(Kind)
#endif
#include "Tasks/Pipe.h"
#include "Containers/Queue.h"
#include "Dom/JsonObject.h"
#include "GenericPlatform/GenericPlatformFile.h"

namespace PawnWire
{
// Admission estimates. Leave 4 MiB for the open block and 16 MiB for
// the single pipe's temporary JSON, strings and recorder housekeeping.
struct FCaptureBudget
{
    static constexpr int64 Limit = 64ll << 20;
    static constexpr int64 Headroom = 20ll << 20;
    std::atomic<int64> Used{Headroom};
    std::atomic<int64> Peak{Headroom};

    bool Acquire(int64 Bytes)
    {
        int64 Old = Used.load();
        do
        {
            if (Bytes < 0 || Bytes > Limit - Old) return false;
        } while (!Used.compare_exchange_weak(Old,Old+Bytes));
        int64 High = Peak.load();
        while (High < Old+Bytes && !Peak.compare_exchange_weak(High,Old+Bytes)) {}
        return true;
    }
};

// One lifetime charge per sealed block, regardless of how many saves pin it.
struct FCaptureCharge
{
    TSharedPtr<FCaptureBudget> Pool;
    int64 Bytes = 0;
    FCaptureCharge() = default;
    FCaptureCharge(const FCaptureCharge&) = delete;
    FCaptureCharge& operator=(const FCaptureCharge&) = delete;
    ~FCaptureCharge() { if (Bytes) Pool->Used -= Bytes; }
    void Shrink(int64 To)
    {
        if (To < Bytes) { Pool->Used -= Bytes - To; Bytes = To; }
    }
    bool Grow(int64 Amount)
    {
        if (!Pool->Acquire(Amount)) return false;
        Bytes += Amount;
        return true;
    }
};

struct FLossWindow
{
    FName Reason;
    double First = 0, Last = 0;
    void Include(FName Why, double From, double To)
    {
        if (Reason.IsNone()) { First = From; Reason = Why; }
        else
        {
            if (Reason != Why) Reason = TEXT("multiple");
            First = FMath::Min(First, From);
        }
        Last = FMath::Max(Last, To);
    }
};

// Each entry owns up to 320 serialized UTF-8 bytes plus string, array and allocator overhead.
struct FBlockIndex
{
    static constexpr int32 MaxBytes=320;
    static constexpr int64 Charge=512;
    FName Track;
    FUtf8String Json;
};

struct FTrackLosses
{
    // The first losses of a block keep their exact time. Beyond that they are added up per track and reason
    // in 100 ms slots, so that a storm of them stays small. A block has its own record, so no slot crosses a seal.
    static constexpr int32 ExactLosses=256;
    static constexpr double SlotSeconds=.1;
    struct FLoss { FName Track, Reason; double First, Last; int32 Count; };
    TMap<FName,int32> Lost;
    TMap<FName,FLossWindow> LossWindows;
    TArray<FLoss> Losses;
    // A range which a cut divides counts whole and ends at the cut. Its count is then an upper bound.
    template<typename Visitor>
    void VisitLosses(double From,double To,Visitor Visit) const
    {
        for (const auto& L:Losses)
        {
            if (L.Last<From || L.First>To) continue;
            Visit(L.Track,L.Count,L.Reason,FMath::Max(L.First,From),FMath::Min(L.Last,To),L.First<From || L.Last>To);
        }
    }
    void Record(FName Track,FName Reason,double At,int32 Count)
    {
        Lost.FindOrAdd(Track)+=Count;
        LossWindows.FindOrAdd(Track).Include(Reason,At,At);
        if (Losses.Num()>=ExactLosses)
        {
            const double Slot=FMath::FloorToDouble(At/SlotSeconds);
            for (int32 I=Losses.Num()-1; I>=ExactLosses; --I)
            {
                FLoss& L=Losses[I];
                const double Other=FMath::FloorToDouble(L.First/SlotSeconds);
                if (Other<Slot) break;
                if (Other==Slot && L.Track==Track && L.Reason==Reason)
                {
                    L.First=FMath::Min(L.First,At);
                    L.Last=FMath::Max(L.Last,At);
                    L.Count+=Count;
                    return;
                }
            }
        }
        Losses.Add(FLoss{Track,Reason,At,At,Count});
    }
    // A loss which lasted, such as a whole block which gave way. A block holds at most one for each track.
    void RecordSpan(FName Track,FName Reason,double From,double To,int32 Count)
    {
        Lost.FindOrAdd(Track)+=Count;
        LossWindows.FindOrAdd(Track).Include(Reason,From,To);
        Losses.Add(FLoss{Track,Reason,From,To,Count});
    }
    int64 LedgerBytes() const { return Losses.GetAllocatedSize()+Lost.GetAllocatedSize()+LossWindows.GetAllocatedSize(); }
    void CompactLedger() { Losses.Shrink(); }
};

// A sealed block's rows: fixed columns, a name table and each row's detail as JSON, then zlib.
// It lives only in this process, so it has no format number and no other reader.
struct FPackedRows
{
    TArray<uint8> Bytes;
    TArray<FName> Names;
    int32 RawSize=0;
    uint32 Checksum=0;
    bool IsValid() const { return RawSize>0; }
    uint32 Integrity() const;
};
bool PackRows(const TArray<FObservation>& Rows,FPackedRows& Out);
// Refuses a pack which is not exactly what PackRows made. Rows is then left as it was.
bool UnpackRows(const FPackedRows& Packed,TArray<FObservation>& Rows);

// Conflict samples have no unambiguous value to store. A clip needs one notice per affected track.
struct FActionConflict
{
    // Inline storage is charged by FChunk::OwnBytes. A cut can exclude individual names.
    struct FEntry { FName Name; double First=0,Last=0; };
    FEntry Entries[8];
    int32 Count=0;
    FEntry Overflow;
    void Observe(FName Name,double Now)
    {
        int32 I=0;
        while (I<Count && Entries[I].Name!=Name) ++I;
        if (I==Count && Count<8) Entries[Count++]={Name,Now,Now};
        if (I<Count) Entries[I].Last=Now;
        else
        {
            if (!Overflow.First) Overflow.First=Now;
            Overflow.Last=Now;
        }
    }
    void Append(const FActionConflict& Block,double From,double To)
    {
        for (int32 I=0; I<Block.Count; ++I)
        {
            const auto& E=Block.Entries[I];
            if (E.First<=To && E.Last>=From) Observe(E.Name,E.Last);
        }
        if (Block.Overflow.First && Block.Overflow.First<=To && Block.Overflow.Last>=From)
            Overflow=Block.Overflow;
    }
};

struct FChunk : FTrackLosses
{
    FActionConflict ActionsConflict,PeerConflict;
    TUniquePtr<FTrackLosses> ManualLoss;
    int64 Possession=0;
    int64 DropsThrough=0;
    bool NoBody=false;
    bool Generic=false;
    FCaptureCharge Charge;
    static int64 DetailCost(const FData& Detail);
    double Start = 0, End = 0;
    TArray<FObservation> Rows;
    TMap<FName,FVector> Held;
    TSet<FName> Keys;
    TMap<FName,float> Pad;
    // The admitted detail of the open block, and the share of it which contact incidents took.
    int32 Bytes = 0, IncidentRows = 0, IncidentBytes = 0;
    // Once sealed, Rows and Packed belong to the writer's pipe. The game thread then reads only the times,
    // the loss records and the charges. The pipe publishes the block's resident size in Settled.
    FPackedRows Packed;
    std::atomic<int64> Settled{0};
    // Everything which stays resident whether or not the rows are packed.
    int64 OwnBytes() const
    {
        // Include both shared ownership records, their allocator slack and ring slots.
        return sizeof(FChunk)+1024+LedgerBytes()+(ManualLoss ? sizeof(FTrackLosses)+ManualLoss->LedgerBytes() : 0)+
            Held.GetAllocatedSize()+Pad.GetAllocatedSize()+Keys.GetAllocatedSize();
    }
    // What sealing charges before the rows are packed. It walks no row.
    int64 RawBound() const { return OwnBytes()+Rows.GetAllocatedSize()+Bytes; }
    int64 PackedBytes() const { return OwnBytes()+Packed.Bytes.GetAllocatedSize()+Packed.Names.GetAllocatedSize(); }
    // Shrinks the rows and adds up what they hold. For a block which stays unpacked.
    int64 Compact();
    // A rolling block prepays one metadata entry per potential output track.
    TSharedPtr<FCaptureCharge> IndexCredit;
    int64 IndexCost() const
    {
        TSet<FName> Names;
        for (const auto& E:Rows) if (E.View!=ECaptureView::Manual) Names.Add(E.Track);
        for (const auto& H:Held) if (!H.Value.IsNearlyZero()) { Names.Add(TEXT("actions")); break; }
        if (Keys.Num() || Pad.Num()) Names.Add(TEXT("keys"));
        return FBlockIndex::Charge*Names.Num();
    }
};

// Why a manual recording has to end before it is stopped.
enum class EClipStop : uint8 { None, Index, Store, Memory, Write };

// Only the writer needs disjoint ranges. Copying the window also checkpoints
// its ranges when a whole block must be rolled back.
struct FClipLossWindow : FLossWindow
{
    struct FSpan { double From,To; };
    TArray<FSpan,TInlineAllocator<17>> Ranges;
    void Include(FName Why,double From,double To)
    {
        FLossWindow::Include(Why,From,To);
        int32 I=0;
        while (I<Ranges.Num() && Ranges[I].To+.25<=From) ++I;
        while (I<Ranges.Num() && Ranges[I].From<To+.25)
        {
            From=FMath::Min(From,Ranges[I].From);
            To=FMath::Max(To,Ranges[I].To);
            Ranges.RemoveAt(I);
        }
        Ranges.Insert(FSpan{From,To},I);
        if (Ranges.Num()>16)
        {
            int32 Closest=1;
            for (int32 J=2; J<Ranges.Num(); ++J)
                if (Ranges[J].From-Ranges[J-1].To<Ranges[Closest].From-Ranges[Closest-1].To) Closest=J;
            Ranges[Closest-1].To=Ranges[Closest].To;
            Ranges.RemoveAt(Closest);
        }
    }
};

namespace Journal { struct FLease; }
struct FStage;
struct FPublication;
struct FClip
{
    TSharedPtr<Journal::FLease> JournalLease;
    FString CapturedUtc;
    FCaptureCharge Metadata;
    TArray<TSharedPtr<FCaptureCharge>> Credits;
    int64 Prepaid=0;
    TSet<FName> InterruptedInputs;
    FActionConflict ActionsConflict,PeerConflict;
    int32 RequestedSeconds=0;
    FString HistoryReason;
    FData Policy;
    FData Network;
    FString Id, Root, Project, Map, World, Mode, Detail, Revision, Build, PluginVersion;
    double Start = 0, Mark = 0, Tail = 0;
    int64 InitialLoss = 0, MarkerSeq = 0;
    bool bKeys = false;
    bool FixedKeys=false; // Replay of a single immutable history generation.
    bool bEveryTickRequested = false, bDenseSamples = false;
    bool bQueueFailed = false; // Producer only. Enqueue one failure per clip.
    double Press = 0;       // Set for an explicit save.
    bool bAfterPlay = false;
    double TailEnd = DBL_MAX;    // Game thread. A tail ends early here when the block after it gives way.
    TArray<TSharedPtr<FJsonValue>> Timeline;
    // Worker-owned after submission
    TArray<FBlockIndex> Index;
    TMap<FName,int32> Totals, Gaps;
    TMap<FName,FClipLossWindow> LossWindows;
    TSet<FName> Bounded;    // Tracks whose loss count is an upper bound.
    TMap<FName,int32> Highlights;
    int32 Mouse=0, WheelUp=0, WheelDown=0;
    bool bCreated = false;
    int64 FirstPossession=0;
    int64 MotionSamples=0;
    bool NeedsPawnSchema=false;
    int64 Size = 0;
    FString Error;
    // blocks.bin.part while the clip is written, and the length of its complete records.
#if PW_TEST_HOST
    bool ProbeSeals=false, ProbeStall=false;
    int32 ProbeOrdinal=0;
    TUniquePtr<IFileHandle> ProbeJournal;
#endif
    TSharedPtr<FStage> Data;
    bool ProtectionReported=false;
    int64 SegmentFrom=0;
    int64 DataBytes=0;
    bool bDamaged=false;    // A record which failed could not be cut off, so the save fails.
    double CutAt=0;         // The end of the last block which reached the clip.
    std::atomic<EClipStop> Stopped{EClipStop::None};
};

enum class EClipAccess : uint8 { Private, Shared, Withdrawn };

struct FReceipt
{
    FString Id, Error, Summary;
    FDateTime SavedUtc;
    bool bMultiplayer = false;

    EClipAccess Access = EClipAccess::Private;
    FString Details, Note, Exclusions = TEXT("diagnostics");
    bool bPolicyReadable = true;
    bool bRecovered = false;
    bool bProtectionFailed = false;
    bool bPrivatePrefix = false;
    FString EndedEarly;    // Why the recording stopped by itself, as a phrase. Empty when it did not.
    void Describe(const FData& Manifest);

    FString ShowCommand() const
    {
        // PowerShell starts neither form without its "./". In a checkout, run it from the checkout's folder.
        const FString Cli = InstalledCli();
        return (Cli.IsEmpty() ? FString(TEXT("./pw.cmd")) : Cli) + TEXT(" clip show ") + Id + (bMultiplayer ? TEXT(" --multiplayer") : TEXT(""));
    }
};

bool Finite(const TSharedPtr<FJsonValue>& Value);
bool Finite(const FJsonObject& Object);
// The detail itself when all its numbers are finite. If not, a copy without those fields, which lists their names
// under LostKey. No field of a game or an adapter can have that name.
inline constexpr const TCHAR* LostKey=TEXT("\x01invalid");
FData Cleaned(const FData& Detail);

namespace Recent { struct FRing; }
class FClipWriter
{
    UE::Tasks::FPipe MetadataPipe{TEXT("PawnWire history cutoffs")};
    std::atomic<bool> Encoding{false};
    UE::Tasks::FPipe Pipe{TEXT("PawnWire clips")};
    TQueue<FReceipt> Finished;
    TQueue<TArray<FString>> Removed;
    std::atomic<int64> Pending{0};
    std::atomic<int64> LastStorage{-1};
    int64 Quota = 2ll*1024*1024*1024;
    FString Revision;
    TArray<TSharedPtr<FPublication>> Waiting;
    TQueue<FString> Notices;
    std::atomic<bool> Scheduled{false}, Automatic{false}, Pumping{false}, Blocked{false};
    void Advance(TSharedPtr<FPublication> Job,double Now,bool Closing=false);
    void Encode(FClip& Clip, const FChunk& Chunk, double Through);
    bool Append(FClip& Clip, const TArray<uint8>& Record);
    int32 IndexLimit=12000;    // Records in one clip.
#if PW_TEST_HOST
    std::atomic<bool> Holding{false};
    int32 Fault=0, FaultAfter=0;    // The pipe's own.
    int64 TrialFree=-1;
#endif
public:
    // A pipe must be empty when it goes. Every seal queues a packing job, so wait for them here.
    ~FClipWriter() { Shutdown(); }
    static FString Directory();
    void Protect(TSharedPtr<Recent::FRing> Ring,TSharedPtr<const FChunk> Chunk,double Now,int32 Seconds,bool Skip);
    void Expire(TSharedPtr<Recent::FRing> Ring);
    void Settle(TSharedPtr<Recent::FRing> Ring);
    void Flush() { Pipe.WaitUntilEmpty(); MetadataPipe.WaitUntilEmpty(); }
#if PW_TEST_HOST
    void TrialFloor() { MetadataPipe.WaitUntilEmpty(); }
    bool TrialEncoding() const { return Encoding.load(); }
    int32 HistoryJobs=0;
#endif
#if PW_TEST_HOST
    void TrialStall() { Pipe.Launch(UE_SOURCE_LOCATION,[]{ FPlatformProcess::Sleep(2.f); }); }
    void TrialQuota(int64 Bytes) { Pipe.Launch(UE_SOURCE_LOCATION,[this,Bytes]{Quota=Bytes;}); }
    // Stops the pipe until TrialRelease, for at most 30 s.
    void TrialHold()
    {
        Holding=true;
        Pipe.Launch(UE_SOURCE_LOCATION,[this]{
            for (const double End=FPlatformTime::Seconds()+30; Holding && FPlatformTime::Seconds()<End;) FPlatformProcess::Sleep(.001f);
        });
    }
    void TrialRelease() { Holding=false; }
    void TrialIndexLimit(int32 Records) { Pipe.Launch(UE_SOURCE_LOCATION,[this,Records]{IndexLimit=Records;}); }
    void TrialFreeSpace(int64 Bytes) { Pipe.Launch(UE_SOURCE_LOCATION,[this,Bytes]{TrialFree=Bytes;}); }
    // Once, after so many records: 1 the next fails halfway through its write, 2 the data file does not open,
    // 3 it cannot take its final name, 4 the flush after them fails.
    void TrialWriteFault(int32 Kind,int32 After=0) { Pipe.Launch(UE_SOURCE_LOCATION,[this,Kind,After]{Fault=Kind; FaultAfter=After;}); }
    // 1: packing fails. 2: a packed block is damaged.
    std::atomic<int32> TrialPackFault{0};
#endif
    TSharedRef<FCaptureBudget> Budget = MakeShared<FCaptureBudget>();
    void FailCapacity(TSharedPtr<FClip> Clip);
    void BeginSession();
    void Remove(TArray<FString> Ids);
    bool ReceiveRemoved(TArray<FString>& Ids) { return Removed.Dequeue(Ids); }
    bool WriteHistory(TSharedPtr<FClip> Clip, const TArray<TSharedPtr<FChunk>>& History, double Through);
    void Write(TSharedPtr<FClip> Clip, TSharedPtr<const FChunk> Chunk, double Through);
    // Packs a sealed block's rows on the pipe. Queue it after the writes which want the rows as they are.
    void Pack(TSharedPtr<FChunk> Chunk);
    void Finish(TSharedPtr<FClip> Clip, double End, int64 Lost, double P95, double Peak);
    bool Receive(FReceipt& Out) { return Finished.Dequeue(Out); }
    int64 StorageBytes() const { return LastStorage.load(); }
    int64 Queued() const { return Pending.load(); }
    bool Notice(FString& Text) { return Notices.Dequeue(Text); }
    bool CanRetry() const { return Blocked.load(); }
    void Pump(bool Retry=false);
    void Shutdown();
    // Names each clip which a late stop leaves unfinished: no receipt will.
    static void WarnUnfinished(const TArray<TSharedPtr<FClip>>& Unfinished);
#if PW_TEST_HOST
    void TrialTick(double Now,bool Retry=false);
    void TrialDrain() { Pipe.WaitUntilEmpty(); MetadataPipe.WaitUntilEmpty(); }
#endif
private:
    void TickJobs(double Now,bool Retry,bool Closing);
};
}
