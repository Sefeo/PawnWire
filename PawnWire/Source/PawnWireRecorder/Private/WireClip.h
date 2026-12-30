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

struct FChunk
{
    int64 Possession=0;
    bool NoBody=false;
    bool Generic=false;
    FCaptureCharge Charge;
    int64 Cost() const { return Bytes + Rows.GetAllocatedSize() + 8192; }
    double Start = 0, End = 0;
    TArray<FObservation> Rows;
    TMap<FName,FVector> Held;
    TSet<FName> Keys;
    TMap<FName,float> Pad;
    int32 Bytes = 0;
    TMap<FName,int32> Lost;
    TMap<FName,FLossWindow> LossWindows;
    int32 IncidentRows = 0;
};

struct FClip
{
    FCaptureCharge Metadata;
    FData Network;
    FString Id, Root, Project, Map, World, Mode, Detail, Revision, Build, PluginVersion;
    double Start = 0, Mark = 0, Tail = 0;
    int64 InitialLoss = 0, MarkerSeq = 0;
    bool bKeys = false;
    bool bEveryTickRequested = false, bDenseSamples = false;
    bool bQueueFailed = false; // Producer only. Enqueue one failure per clip.
    double Press = 0;
    TArray<TSharedPtr<FJsonValue>> Timeline;
    // Worker-owned after submission
    TArray<TSharedPtr<FJsonValue>> Index;
    TMap<FName,int32> Totals, Gaps;
    TMap<FName,FLossWindow> LossWindows;
    TMap<FName,int32> Highlights;
    int32 Mouse=0, WheelUp=0, WheelDown=0;
    bool bCreated = false;
    int64 FirstPossession=0;
    int64 MotionSamples=0;
    bool NeedsPawnSchema=false;
    int64 Size = 0;
    FString Error;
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
    void Describe(const FData& Manifest);

    FString ShowCommand() const
    {
        // PowerShell starts neither form without its "./". In a checkout, run it from the checkout's folder.
        const FString Cli = InstalledCli();
        return (Cli.IsEmpty() ? FString(TEXT("./pw.cmd")) : Cli) + TEXT(" clip show ") + Id + (bMultiplayer ? TEXT(" --multiplayer") : TEXT(""));
    }
};

class FClipWriter
{
    UE::Tasks::FPipe Pipe{TEXT("PawnWire clips")};
    TQueue<FReceipt> Finished;
    TQueue<TArray<FString>> Removed;
    std::atomic<int64> Pending{0};
    int64 Used = -1;
    int64 Quota = 2ll*1024*1024*1024;
    FString Revision;
    bool Reserve(const FClip& Clip, int64 Cost);
    void Encode(FClip& Clip, const FChunk& Chunk, double Through);
public:
    static FString Directory();
#if PW_TEST_HOST
    void TrialStall() { Pipe.Launch(UE_SOURCE_LOCATION,[]{ FPlatformProcess::Sleep(2.f); }); }
    void TrialQuota(int64 Bytes) { Pipe.Launch(UE_SOURCE_LOCATION,[this,Bytes]{Quota=Bytes; Used=-1;}); }
#endif
    TSharedRef<FCaptureBudget> Budget = MakeShared<FCaptureBudget>();
    void FailCapacity(TSharedPtr<FClip> Clip);
    void BeginSession();
    void Remove(TArray<FString> Ids);
    bool ReceiveRemoved(TArray<FString>& Ids) { return Removed.Dequeue(Ids); }
    bool WriteHistory(TSharedPtr<FClip> Clip, const TArray<TSharedPtr<FChunk>>& History, double Through);
    void Write(TSharedPtr<FClip> Clip, TSharedPtr<const FChunk> Chunk, double Through);
    void Finish(TSharedPtr<FClip> Clip, double End, int64 Lost, double P95, double Peak);
    bool Receive(FReceipt& Out) { return Finished.Dequeue(Out); }
    int64 Queued() const { return Pending.load(); }
    void Shutdown() { Pipe.WaitUntilEmpty(); }
};
}
