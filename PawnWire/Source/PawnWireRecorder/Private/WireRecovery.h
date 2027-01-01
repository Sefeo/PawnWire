// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "WireJournal.h"
#include "WireStorage.h"
#include "Async/Future.h"

namespace PawnWire::Recovery
{
enum class EAction { Inspect, Recover, Finish, Discard };
// Unproven is our own journal beside data of which it proves nothing.
enum class EState { Blocked, DiscardOnly, Recoverable, Finishable, Published, Discarded, Unproven };
struct FRequest
{
    FString Root,Id,Project;
    FGuid Generation;
    Storage::Candidate Candidate;
    Storage::Inventory Files;
    EAction Action=EAction::Inspect;
    bool History=false;
#if PW_TEST_HOST
    TFunction<void(const TCHAR*)> BeforeCheck;
    FString Stop;
    int64 Free=-1;
#endif
};
struct FOutcome
{
    Storage::Result Status=Storage::Result::Identity;
    EState State=EState::Blocked;
    int64 Required=0,Through=0,Drops=0;
    bool Revoked=false;         // History which was to be deleted.
    bool HistoryFull=false;     // The limit for recent history refused, not the one for the whole store.
    FString Captured,Damage;
    Journal::EPress Press=Journal::EPress::None;
    Journal::EResult Replayed=Journal::EResult::IO;
};
Storage::Result Snapshot(FRequest& Request);
FOutcome Apply(const FRequest& Request,const std::atomic<bool>& Cancel);

class FWorker
{
    std::atomic<bool> Cancel{false};
    TFuture<FOutcome> Pending;
public:
    bool Start(FRequest Request);
    bool Poll(FOutcome& Out);
    void CancelWork() { Cancel=true; }
#if PW_TEST_HOST
    bool TrialReady() const { return Pending.IsValid() && Pending.IsReady(); }
#endif
    void Shutdown();
    ~FWorker() { Shutdown(); }
};

// A journal of this project which no process holds. A readable header is no proof of a usable clip.
struct FFound
{
    FString Id,Captured;
    FGuid Generation;
    bool FromSave=false,History=false;
};
constexpr int32 MaxFound=64;
// Reads first frames only, never recorded data. Folders without a journal are nobody's and stay unlisted.
TArray<FFound> Discover(const FString& Root,const FString& Project,const std::atomic<bool>& Cancel);

struct FItem : FFound
{
    FRequest Request;       // The files as the last check found them.
    FOutcome Outcome;
    uint64 Revision=0;      // The library's, when the check started.
    bool Checked=false;     // Outcome still describes this item.
    bool Offers(EAction Action) const;
    FString Describe() const;
};

// The state behind the interrupted recordings in the panel, and what the user may do with each. Only a check or a
// choice of the user touches a recording. Game thread only.
class FReview
{
    const FString Root,Project;
    FWorker Worker;
    TFuture<TArray<FFound>> Scan;
    std::atomic<bool> Stop{false};
    bool Wanted=true,Closed=false;
    bool Overlapped=false;  // The worker ran during this scan, whose claim hides its recording from it.
    FString Active;
    EAction Doing=EAction::Inspect;
    bool Start(FItem& Item,EAction Action);
    void Merge(const TArray<FFound>& Found);
public:
    TArray<FItem> Items;    // Newest first.
    FString Message;        // What went wrong or what the last choice did.
    uint32 Changes=0;       // Rises with every change of Items, Message or what is running.
    uint32 Actions=0;       // Rises when a choice has run, which may have changed the store.
#if PW_TEST_HOST
    TFunction<void(FRequest&)> Prepare;
    bool TrialScanned() const { return Scan.IsValid() && Scan.IsReady(); }
    bool TrialWorked() const { return Worker.TrialReady(); }
#endif
    FReview(FString InRoot,FString InProject) : Root(MoveTemp(InRoot)),Project(MoveTemp(InProject)) {}
    ~FReview() { Shutdown(); }
    FItem* Find(const FString& Id);
    bool Busy() const { return !Active.IsEmpty(); }
    bool Working(const FString& Id) const { return Active==Id; }
    bool Scanning() const { return Wanted || Scan.IsValid(); }
    void Rescan() { Wanted=!Closed; }
    // Revision is the library's. A check holds until it changes, and a choice needs a check which still holds.
    bool Check(const FString& Id,uint64 Revision);
    bool Act(const FString& Id,EAction Action,uint64 Revision);
    bool Pump(uint64 Revision);     // True when a choice has just run.
    void CancelWork();
    void Shutdown();
};
}
