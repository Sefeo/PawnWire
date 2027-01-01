// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "WireRecovery.h"

namespace PawnWire::Recent
{
using Journal::FBytes;
using Storage::Result;
constexpr int32 Slots=32;
// Blocks are sealed just after two seconds, so a window of two seconds would hold almost none.
constexpr int32 MinSeconds=3;
struct FEntry
{
    int64 Ordinal=0,From=0,To=0;
    int32 Slot=0,Length=0;
    uint32 Crc=0,Reserved=0;
};
struct FRotation
{
    FGuid Generation;
    int64 Revision=0,Oldest=0,Floor=0,Boundary=0,Gap=0;
    int32 Count=0,Window=0;
    FEntry Items[Slots]{};
};
// Fixed location after the immutable opening frame. Never fall back to the
// other table. A torn selector is a refusal, even if both tables look good.
struct FControl
{
    FGuid Generation;
    int64 Revision=0,Floor=0,Boundary=0,Gap=0;
    int64 First=0,Last=0,Ticks=0;
    int32 Data=0,Manifest=0;
    uint32 Damage=0,MissingStart=0,Discarding=0,Revoked=0;
    uint32 DataCrc=0,ManifestCrc=0,TableCrc=0,Crc=0;
};
struct FDisk
{
    FBytes Opening;
    FControl Control{};
    FRotation Table{};
    Storage::Reservation* Owner=nullptr;
    static FString Leaf(const FGuid& Generation,int32 Slot);
    Result Load(Storage::Reservation& Space);
#if PW_TEST_HOST
    FString Fault;
#endif
    bool Freeze();
    bool Rotate();
    Result Read(const FStage& File,const FEntry& Entry,Journal::FSegment& Out) const;
};
struct FRing : FDisk
{
    const FGuid Generation=FGuid::NewGuid();
    TSharedPtr<FClip> Identity;
    std::atomic<bool> Revoked{false},Updating{false},Failed{false},CleanupPending{false},Stopped{false};
    std::atomic<int64> Requested{0},Clock{0},Skipped{0},Acknowledged{0},Through{0},Span{0};
    std::atomic<int32> Window{30};
    std::atomic<bool> Settled{false};   // The work queued before the end of its Play has run.
    std::atomic<bool> Marked{false};    // The disk says that this history is revoked.
    std::atomic<bool> Gone{false};      // Nothing of it is left on the disk.
    // Game thread only.
    int64 Next=0;
    uint32 Play=0;          // The Play it was made in.
    bool Ended=false;       // That Play has ended normally.
    bool Asked=false;
    double ClosedAt=0,Retry=0;
    int32 Tries=0;
    Storage::Inventory Owned;
    bool Reload=false; // Metadata pipe only. A failed write leaves the selector uncertain.
#if PW_TEST_HOST
    bool RejectSpare=false;
    // What the cost trial reads from the game thread.
    std::atomic<int32> Made{0},Retired{0},Conflicts{0};
    std::atomic<int64> Stored{0},Rejected{0};
    TMap<FString,int64> SlotBytes; // Metadata pipe only, including a spare until its handle retires.
    std::atomic<double> WriteMs{0},RetireMs{0};
#endif
    void Update(int64 Ordinal=0,FClip* Clip=nullptr);
    void RetireExpired();
    void Erase();
};
}
