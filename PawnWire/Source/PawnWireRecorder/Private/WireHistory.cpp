// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "WireHistory.h"
#include "Serialization/MemoryReader.h"

namespace PawnWire::Recent
{
static constexpr int32 Tail=sizeof(FControl)+2*sizeof(FRotation);
static constexpr int32 OpeningLimit=65536+36+sizeof(Storage::Prefix);
static constexpr int64 MaxClock=4503599627370495ll;

FString FDisk::Leaf(const FGuid& Generation,int32 Slot)
{
    return FString::Printf(TEXT("history-%s-%02d.seg"),*Generation.ToString(EGuidFormats::Digits),Slot);
}

Result FDisk::Load(Storage::Reservation& Space)
{
    Owner=&Space;
    const int64 Length=Storage::JournalSize(Space);
    if (Length<0) return Result::IO;
    const int64 Size=Length-Tail;
    if (Size<=int64(sizeof(Storage::Prefix)) || Size>OpeningLimit) return Result::Identity;
    Opening.SetNumUninitialized(Size);
    // Only a successful read can establish corrupt metadata. Even a short
    // read on the pinned journal must block recovery and destructive actions.
    if (Space.Read(0,Opening.GetData(),Size)!=Result::Ok) return Result::IO;
#if PW_TEST_HOST
    if (Fault==TEXT("control_io")) return Result::IO;
#endif
    if (Space.Read(Size,&Control,sizeof(Control))!=Result::Ok) return Result::IO;
    if (Control.Crc!=FCrc::MemCrc32(&Control,STRUCT_OFFSET(FControl,Crc)) ||
        FMemory::Memcmp(&Control.Generation,Space.Header.Generation,16) || Control.Revision<=0 ||
        Control.Floor<0 || Control.Floor>Control.Boundary || Control.Boundary>MaxClock ||
        Control.Revoked>1 || Control.Discarding>1 || Control.MissingStart>1 || Control.Damage>1 ||
        Control.Ticks<0 || Control.Ticks>FDateTime::MaxValue().GetTicks()) return Result::Identity;
    const auto Offset=Size+sizeof(Control)+(Control.Revision%2)*sizeof(Table);
#if PW_TEST_HOST
    if (Fault==TEXT("table_io")) return Result::IO;
#endif
    if (Space.Read(Offset,&Table,sizeof(Table))!=Result::Ok) return Result::IO;
    if (FCrc::MemCrc32(&Table,sizeof(Table))!=Control.TableCrc ||
        Table.Revision!=Control.Revision || Table.Generation!=Control.Generation ||
        Table.Count<0 || Table.Count>Slots || Table.Window<1 || Table.Window>30 ||
        Table.Floor>Control.Floor || Table.Boundary>Control.Boundary) return Result::Identity;
    int64 Last=0,End=0,Total=0;
    uint64 Used=0;
    for (int32 I=0; I<Table.Count; ++I)
    {
        const auto& E=Table.Items[I];
        if (E.Ordinal<=Last || E.From<End || E.To<E.From || E.To>Control.Boundary ||
            E.Slot<0 || E.Slot>Slots || (Used&(1ull<<E.Slot)) || E.Length<=0 ||
            (Total+=E.Length)>Storage::HistoryLimit) return Result::Identity;
        Used|=1ull<<E.Slot;
        End=E.To;
        Last=E.Ordinal;
    }
    return !Table.Count || Table.Items[0].Ordinal==Table.Oldest ? Result::Ok : Result::Identity;
}

bool FDisk::Freeze()
{
#if PW_TEST_HOST
    if (Fault==TEXT("control_write")) return false;
#endif
    Control.Crc=FCrc::MemCrc32(&Control,STRUCT_OFFSET(FControl,Crc));
    int64 End=0;
    FControl Check;
    return Owner->Append(Opening.Num(),&Control,sizeof(Control),End) && ::FlushFileBuffers(Owner->File) &&
        Owner->Read(Opening.Num(),&Check,sizeof(Check))==Result::Ok && !FMemory::Memcmp(&Control,&Check,sizeof(Check));
}

bool FDisk::Rotate()
{
    Table.Generation=Control.Generation;
    Table.Floor=Control.Floor;
    Table.Boundary=Control.Boundary;
    Table.Gap=Control.Gap;
    Table.Oldest=Table.Count ? Table.Items[0].Ordinal : 0;
    Table.Revision=++Control.Revision;
    Control.TableCrc=FCrc::MemCrc32(&Table,sizeof(Table));
    int64 End=0;
    const int64 Offset=Opening.Num()+sizeof(Control)+(Control.Revision%2)*sizeof(Table);
    FRotation Check;
    if (!Owner->Append(Offset,&Table,sizeof(Table),End) || !::FlushFileBuffers(Owner->File) ||
        Owner->Read(Offset,&Check,sizeof(Check))!=Result::Ok || FMemory::Memcmp(&Check,&Table,sizeof(Table))) return false;
#if PW_TEST_HOST
    if (Fault==TEXT("before_selector")) return false;
#endif
    return Freeze();
}

// The outer checksum binds generation, ordinal, time range, version, frame and PWB1 bytes.
// The ordinary replay checks the seal independently, including the header CRC and policy.
struct FSeal
{
    FGuid Generation;
    int64 Ordinal=0,From=0,To=0;
    int32 Version=1,FrameBytes=0;
};

Result FDisk::Read(const FStage& File,const FEntry& Entry,Journal::FSegment& Out) const
{
    const int64 Size=File.Length();
    if (Size<0) return Result::IO;
    if (Entry.Length<=int32(sizeof(FSeal)) || Entry.Length>Storage::HistoryLimit || Size!=Entry.Length) return Result::Identity;
    FSeal H;
    if (!File.Read(0,&H,sizeof(H))) return Result::IO;
    if (H.Version!=1 || H.Generation!=Control.Generation ||
        H.Ordinal!=Entry.Ordinal || H.From!=Entry.From || H.To!=Entry.To ||
        H.FrameBytes<1 || H.FrameBytes>OpeningLimit || H.FrameBytes>Entry.Length-int32(sizeof(H))) return Result::Identity;
    Out.Frames=Opening;
    Out.Frames.AddUninitialized(H.FrameBytes);
    Out.Records.SetNumUninitialized(Entry.Length-sizeof(H)-H.FrameBytes);
    auto* Frame=Out.Frames.GetData()+Opening.Num();
    if (!File.Read(sizeof(H),Frame,H.FrameBytes) ||
        (Out.Records.Num() && !File.Read(sizeof(H)+H.FrameBytes,Out.Records.GetData(),Out.Records.Num()))) return Result::IO;
    uint32 Sum=FCrc::MemCrc32(Frame,H.FrameBytes,FCrc::MemCrc32(&H,sizeof(H)));
    if (FCrc::MemCrc32(Out.Records.GetData(),Out.Records.Num(),Sum)!=Entry.Crc) return Result::Identity;
    FMemoryReader Stream(Out.Frames),Data(Out.Records);
    auto Replay=Journal::Replay(Stream,Data,FPaths::GetCleanFilename(FString(Owner->Folder.c_str())),Journal::ProjectIdentity());
    if (Replay.Result!=Journal::EResult::Prefix || Replay.Seals!=1 || Replay.Bytes!=Out.Records.Num() ||
        Replay.First!=H.From || Replay.Ends.Last()!=H.To || !Replay.History) return Result::Identity;
    Out.From=H.From;
    Out.To=H.To;
    Out.Facts=Replay.State;
    Out.Frames.Empty();
    return Result::Ok;
}

static FString Path(const Storage::Reservation& Owner,const FString& Name)
{
    return FString(Owner.Folder.c_str())+TEXT("\\")+Name;
}

void FRing::RetireExpired()
{
    CleanupPending=false;
#if PW_TEST_HOST
    const double Started=FPlatformTime::Seconds();
    const int32 Before=Retired;
#endif
    for (auto It=Owned.CreateIterator(); It; ++It)
    {
        bool Keep=false;
        for (int32 I=0; I<Table.Count; ++I)
            Keep|=It.Key()==Leaf(Control.Generation,Table.Items[I].Slot);
        if (Keep) continue;
        FStage File;
        if (File.Acquire(Path(*Owner,It.Key()),&It.Value())!=Result::Ok || File.Discard()!=Result::Ok)
        {
            CleanupPending=true;
#if PW_TEST_HOST
            ++Conflicts;
#endif
            continue;
        }
#if PW_TEST_HOST
        SlotBytes.Remove(It.Key());
#endif
        It.RemoveCurrent();
#if PW_TEST_HOST
        ++Retired;
#endif
    }
#if PW_TEST_HOST
    if (Retired!=Before) RetireMs=(FPlatformTime::Seconds()-Started)*1000;
#endif
}

// After a revocation. It needs no readable metadata: every file here was made and identified by this ring.
void FRing::Erase()
{
    Table.Count=0;
    for (auto& Item:Table.Items) Item={};
    Through=Span=0;
    RetireExpired();
    if (CleanupPending || Owned.Num()) return;
    Failed=Owner->Retire()!=Result::Ok;
    if (Failed) return;
    // Succeeds only for an empty folder.
    ::RemoveDirectoryW(*Identity->Root);
    Gone=true;
}

// The metadata pipe owns every file operation. It cannot queue behind save
// encodes. Its first task may arrive before the first encode has started.
void FRing::Update(int64 Ordinal,FClip* Clip)
{
    if (Stopped)
    {
        if (Owner && Owner->Open()) Owner->Release();
        return;
    }
    if (Revoked && (!Owner || !Owner->Open()))
    {
        Gone=true;
        return;
    }
    if ((Owner && !Owner->Open()) || (!Owner && (!Clip || Failed))) return;
    if (!Owner)
    {
        if (!Journal::CreateFolder(Identity->Root)) { Failed=true; return; }
        Identity->Revision=Clip->Revision;
        Journal::Start(*Identity,Storage::StoreLimit,-1,true,Generation,Tail);
        auto& J=*Identity->JournalLease;
        Owner=J.Space.Get();
        Control.Generation=J.Generation;
        if (!Identity->Error.IsEmpty() || J.Failed || J.Bytes>OpeningLimit)
        {
            Failed=true;
            Owner->Retire();
            return;
        }
        Opening.SetNumUninitialized(J.Bytes);
        if (Owner->Read(0,Opening.GetData(),J.Bytes)!=Result::Ok) { Failed=true; return; }
    }
    if (Reload)
    {
        // The write might have failed on either side of the selector change.
        // Re-read under the same lease before pruning or reusing any slot.
        FDisk Durable;
        if (Durable.Load(*Owner)!=Result::Ok || Durable.Control.Ticks || Durable.Control.Discarding)
        {
            if (Revoked) Erase();
            return;
        }
        Opening=MoveTemp(Durable.Opening);
        Control=Durable.Control;
        Table=Durable.Table;
        Reload=false;
    }
    auto Advance=[&]{
        Control.Floor=FMath::Max(Control.Floor,Requested.load());
        Control.Boundary=FMath::Max(Control.Floor,Clock.load());
        Control.Gap=FMath::Max(Control.Gap,Skipped.load());
        Table.Window=Window;
        if (Revoked)
        {
            Control.Revoked=1;
            Control.Floor=Control.Boundary;
        }
    };
    Advance();
    if (Opening.IsEmpty())
    {
        if (Revoked) Erase();
        return;
    }
    if (Control.Revision && !Freeze())
    {
        Failed=true;
        Reload=true;
        if (Revoked) Erase();
        return;
    }
    if (Control.Revision && Control.Revoked) Marked=true;
    // Retry cleanup on later ticks. A busy expired file must never disable
    // future cutoff writes, nor let us consume a second spare.
    if (CleanupPending) RetireExpired();
    FEntry New;
    auto Write=[&]{
        if (CleanupPending || Stopped || Failed || !Clip || !Clip->Error.IsEmpty() || !Clip->JournalLease || Clip->JournalLease->Failed ||
            Revoked || Table.Window<MinSeconds) return false;
        auto& J=*Clip->JournalLease;
        FSeal H{Control.Generation,Ordinal,Clip->SegmentFrom,Journal::Micros(Clip->CutAt-Clip->Start),1,J.Frames.Num()};
        if (H.From<Control.Floor || H.To<H.From || H.To>Control.Boundary) return false;
        int32 Eligible=0;
        uint64 Used=0;
        for (int32 I=0; I<Table.Count; ++I)
        {
            const auto& Entry=Table.Items[I];
            Used|=1ull<<Entry.Slot;
            if (Entry.From>=Control.Floor) ++Eligible;
        }
        if (Eligible>=Slots) return false;
        int32 Slot=0;
        while (Used&(1ull<<Slot)) ++Slot;
        const auto Name=Leaf(Control.Generation,Slot);
        const int32 Length=sizeof(H)+J.Frames.Num()+J.Records.Num();
#if PW_TEST_HOST
        if (RejectSpare) return false;
#endif
        if (Owner->Grow(Opening.Num()+Tail+Length,Storage::StoreLimit)!=Result::Ok) return false;
        FStage File;
        if (File.Acquire(Path(*Owner,Name),nullptr)!=Result::Ok) return false;
        if (File.Identify(Owned.Add(Name))!=Result::Ok) return false;
        const uint32 Sum=FCrc::MemCrc32(J.Frames.GetData(),J.Frames.Num(),FCrc::MemCrc32(&H,sizeof(H)));
        New={Ordinal,H.From,H.To,Slot,Length,FCrc::MemCrc32(J.Records.GetData(),J.Records.Num(),Sum)};
        Journal::FSegment Verified;
        const bool VerifiedWrite=File.Write(reinterpret_cast<const uint8*>(&H),sizeof(H)) &&
            File.Write(J.Frames.GetData(),J.Frames.Num()) && (!J.Records.Num() || File.Write(J.Records.GetData(),J.Records.Num())) &&
            File.Flush() && Read(File,New,Verified)==Result::Ok;
#if PW_TEST_HOST
        // Before retirement the new file and all surviving old files coexist.
        const int64 Actual=File.Length();
        if (Actual<0) Failed=true;
        SlotBytes.Add(Name,Actual);
        int64 Peak=Opening.Num()+Tail;
        for (const auto& Pair:SlotBytes) Peak+=Pair.Value;
        Stored=FMath::Max(Stored.load(),Peak);
#endif
        return VerifiedWrite;
    };
#if PW_TEST_HOST
    const double Started=FPlatformTime::Seconds();
#endif
    const bool Written=Ordinal && Write();
#if PW_TEST_HOST
    if (Written) { WriteMs=(FPlatformTime::Seconds()-Started)*1000; }
#endif
    Advance();
    int32 N=0;
    for (int32 I=0; I<Table.Count; ++I)
        if (!Revoked && Table.Items[I].From>=Control.Floor) Table.Items[N++]=Table.Items[I];
    const bool Admitted=Written && !Revoked && New.From>=Control.Floor;
    if (Admitted) Table.Items[N++]=New;
    else if (Ordinal) Control.Gap=FMath::Max(Control.Gap,Ordinal);
    for (int32 I=N; I<Table.Count; ++I) Table.Items[I]={};
    Table.Count=N;
    if (Stopped) return;
    if (!Rotate())
    {
        // The in-memory selector may now be ahead of the disk. Do not use it again.
        Failed=true;
        Reload=true;
        if (Revoked) Erase();
        return;
    }
    if (Control.Revoked) Marked=true;
    Acknowledged=Control.Floor;
    Through=N ? Table.Items[N-1].To : 0;
    int32 First=N-1;
    while (First>0 && Table.Items[First-1].Ordinal+1==Table.Items[First].Ordinal &&
        Table.Items[First-1].To==Table.Items[First].From) --First;
    Span=N ? Through.load()-Table.Items[First].From : 0;
#if PW_TEST_HOST
    if (Admitted) ++Made;
#endif
    if (Control.Revoked) return Erase();
    RetireExpired();
    Owner->Lower(Opening.Num()+Tail);
#if PW_TEST_HOST
    Stored=FMath::Max<int64>(Stored.load(),Opening.Num()+Tail);
#endif
}
}

namespace PawnWire
{
void FClipWriter::Expire(TSharedPtr<Recent::FRing> Ring)
{
    if (Ring->Updating.exchange(true)) return;
    MetadataPipe.Launch(UE_SOURCE_LOCATION,[Ring]{
        Ring->Updating=false;
        Ring->Update();
    });
}

// Says when everything queued for this history so far has run, its last block included.
void FClipWriter::Settle(TSharedPtr<Recent::FRing> Ring)
{
    Pipe.Launch(UE_SOURCE_LOCATION,[this,Ring]{
        MetadataPipe.Launch(UE_SOURCE_LOCATION,[Ring]{ Ring->Settled=true; });
    });
}

void FClipWriter::Protect(TSharedPtr<Recent::FRing> Ring,TSharedPtr<const FChunk> Chunk,double Now,int32 Seconds,bool Skip)
{
    if (Ring->Stopped || Ring->Revoked) return;
    const double Origin=Ring->Identity->Start;
    const int64 End=FMath::Max<int64>(0,Journal::Micros(Now-Origin));
    const int32 Window=FMath::Min(30,Seconds);
    Ring->Window=Window;
    Ring->Clock=FMath::Max(End,Ring->Clock.load());
    Ring->Requested=FMath::Max<int64>(Ring->Requested.load(),End-int64(Window)*1000000);
    const int64 Ordinal=Chunk ? ++Ring->Next : 0;
    if (!Chunk || Skip || Ring->Failed || Encoding.exchange(true))
    {
        if (Ordinal)
        {
            Ring->Skipped=Ordinal;
#if PW_TEST_HOST
            ++Ring->Rejected;
#endif
        }
        Expire(Ring);
        return;
    }
#if PW_TEST_HOST
    ++HistoryJobs;
#endif
    Expire(Ring);
    Pipe.Launch(UE_SOURCE_LOCATION,[this,Ring,Ordinal,Chunk,Now,Origin]{
        auto C=MakeShared<FClip>();
        C->Mode=Ring->Identity->Mode;
        C->Policy=Ring->Identity->Policy;
        C->Revision=Revision;
        C->Start=Origin;
        C->bCreated=true;
        C->bKeys=Ring->Identity->bKeys;
        C->SegmentFrom=Journal::Micros(Chunk->Start-Origin);
        C->Metadata.Pool=Budget;
        C->JournalLease=MakeShared<Journal::FLease>();
        C->JournalLease->Segment=true;
        C->JournalLease->Sequence=1;
        C->JournalLease->Generation=Ring->Generation;
        if (!Ring->Revoked && !Ring->Failed && C->SegmentFrom>=Ring->Requested)
            Encode(*C,*Chunk,Now);
        else C->Error=TEXT("expired");
        MetadataPipe.Launch(UE_SOURCE_LOCATION,[this,Ring,Ordinal,C]{
#if PW_TEST_HOST
            const int32 Before=Ring->Made;
#endif
            Ring->Update(Ordinal,&C.Get());
#if PW_TEST_HOST
            if (Before==Ring->Made) ++Ring->Rejected;
#endif
            Encoding=false;
        });
    });
}
}
