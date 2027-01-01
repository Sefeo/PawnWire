// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "WireClip.h"

namespace PawnWire::Storage { struct Reservation; struct Candidate; enum class Result; }
namespace PawnWire::Journal
{
using FBytes=TArray<uint8>;
enum class EResult : uint8 { Prefix, Final, Torn, BadJournal, Unsupported, Foreign, Damaged, Uncommitted, IO, Limit };
// What a save's journal proves about the key press. A recording has none.
enum class EPress : uint8 { None, Verified, BeforePress, Unverified, PostPlay };
// Where to find a verified row. It holds nothing the row says beyond its kind.
struct FCited
{
    int64 Seq=0,At=0;
    int32 Block=0;
    FString Track,Kind;
};
// Chosen from every verified row, for the Reader to filter by the grant. Each track is chosen by itself, and so are
// the object snapshots which another track caused, so that leaving a track out changes nothing about the others.
struct FEvidence
{
    TMap<FString,TArray<FCited>> Recent;            // The latest of each kind, at most two kinds.
    TMap<FString,TPair<FCited,FCited>> Changes;     // The latest two comparable observations which differ.
    FCited Fault;                                   // The latest error or Blueprint exception.
    FData Json(const FData& State) const;
};
struct FReplay
{
    EResult Result=EResult::IO;
    FData Header, State, Final;
    int64 Origin=0,First=0;
    bool History=false, MissingStart=false;
    FValues ExactPoints;
    int64 StopSeq=0,StopTime=0;
    FString Damage;
    int32 RejectedSeal=0;
    FData Save;     // The header's record of an explicit save.
    EPress Press=EPress::None;
    FEvidence Evidence;
    TArray<FBlockIndex> Index;
    TArray<int64> Ends;
    int64 Bytes=0;
    int32 Seals=0;
    bool Playable() const { return State && State->GetObjectField(TEXT("counts"))->Values.Num()>0; }
};

struct FLease
{
    FGuid Generation;
    int64 Bytes=0, Committed=0;
    uint32 Sequence=0;
    int32 Points=0;
    TSharedPtr<Storage::Reservation> Space;
    int64 Quota=0, Free=-1;
    bool Failed=false;
    FBytes Frames,Records;
    bool Segment=false;
    FString Reserve(int64 Extent);
    void Release();
    ~FLease();
    bool Append(uint16 Kind,const FData& Body,int64 Held);
    Storage::Result Retire();
};

bool CreateFolder(const FString& Root);
FString ProjectIdentity();
// The double nearest to this many microseconds, which is the only one the Reader accepts. Under fast floating point
// the compiler divides by multiplying, and then Us/1e6 misses it for almost every third time.
double InSeconds(int64 Us);
Storage::Result Claim(Storage::Reservation& Space,const Storage::Candidate& Expected,
    const FGuid& Generation,const FString& Id,const FString& Project);
// Reads the first frame of a journal which nobody holds. Ok only for a recording of this project under this id.
// It proves no playable clip.
Storage::Result Peek(const FString& Root,const FString& Id,const FString& Project,FGuid& Generation,FData& Header);
void Start(FClip& C,int64 Quota,int64 Free,bool History=false,FGuid Generation=FGuid(),int64 Tail=0);
int64 Micros(double SecondsValue);
bool PackRecord(const FData&,const FString&,int64,int64,uint32,FBytes&,uint32&,uint32&,uint32&);
struct FSegment
{
    int64 From=0,To=0;
    FBytes Frames,Records;
    FData Facts;
};
bool Assemble(const FData& Header,const TArray<FSegment>& Run,FReplay& Out,FBytes& Data,const std::atomic<bool>& Cancel);
// Press says that this group wrote the row of the save marker.
void Commit(FClip& C,double From,int64 Before,int32 Count,uint32 Headers,bool Press,int64 Held);
void Complete(FClip& C,const FData& Manifest,int64 Size,const FString& Crc,int64 Held);
bool Published(const FClip& C,int64 Size,const FString& Crc);
bool Decode(const FBytes& Raw,FData& Out);
FReplay Replay(FArchive& Stream,FArchive& Data,const FString& Id,const FString& Project);

// Shared by the producer and replay. Only locally constructed objects reach the index serializer.
FData Identity(const FClip& C);
FData Producer(const FClip& C,double Ending);
void Observed(const FClip& C,const FData& M);
bool IndexText(const FData& Entry,FUtf8String& Text);
#if PW_TEST_HOST
bool Corpus();
// Leaves one interrupted recording in the store: one checkpoint and its data without a manifest, a complete save
// whose manifest was never published, a published one beside its journal, or a checkpoint whose data is gone but for
// a few bytes. Into writes it through that recorder's writer, whose owner takes the receipt.
enum class ELeft { Checkpoint, Complete, Published, Unproven };
bool Leave(FString& Id,ELeft Kind=ELeft::Checkpoint,FClipWriter* Into=nullptr);
bool LeaveEach();   // One of each, for a person to look at.
void Compare(const FClip& C,const FData& Manifest);
#endif
}
