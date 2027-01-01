// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// Test-host experiment on a sealed block in the writer pipe. No saved-format changes.
namespace PawnWire::PackTrial
{
using FEncode=TFunctionRef<void(FClip&,const FChunk&)>;

static bool EqualOutput(FChunk& Block,double Start,FEncode Encode)
{
    FPackedRows Packed;
    TArray<FObservation> Restored;
    if (!PackRows(Block.Rows,Packed) || !UnpackRows(Packed,Restored) || Restored.Num()!=Block.Rows.Num()) return false;
    auto Damaged=Packed;
    Damaged.Bytes[Damaged.Bytes.Num()/2]^=1;
    if (UnpackRows(Damaged,Restored)) return false;
    Damaged=Packed;
    Damaged.Bytes.Pop();
    if (UnpackRows(Damaged,Restored)) return false;
    Damaged=Packed;
    ++Damaged.RawSize;
    if (UnpackRows(Damaged,Restored)) return false;
    Damaged=Packed;
    Damaged.Names.Add(TEXT("invalid"));
    if (UnpackRows(Damaged,Restored) || !UnpackRows(Packed,Restored)) return false;
    for (const TCHAR* View:{TEXT("Manual"),TEXT("Full")})
    {
        FClip A,B;
        A.Start=B.Start=Start;
        A.Mode=B.Mode=View;
        A.Root=FClipWriter::Directory()/FGuid::NewGuid().ToString(EGuidFormats::Digits);
        B.Root=FClipWriter::Directory()/FGuid::NewGuid().ToString(EGuidFormats::Digits);
        Encode(A,Block);
        TArray<FObservation> Raw=MoveTemp(Block.Rows);
        Block.Packed=Packed;
        Encode(B,Block);
        Block.Packed=FPackedRows();
        Block.Rows=MoveTemp(Raw);
        bool Same=A.Error.IsEmpty() && B.Error.IsEmpty() && A.Index.Num()==B.Index.Num() &&
            (Block.Rows.IsEmpty() || A.Index.Num()>0);
        for (int32 I=0; Same && I<A.Index.Num(); ++I)
            Same=A.Index[I].Json.Equals(B.Index[I].Json,ESearchCase::CaseSensitive);
        A.Data.Reset();
        B.Data.Reset();
        A.JournalLease.Reset();
        B.JournalLease.Reset();
        if (Same && A.Index.Num())
        {
            TArray<uint8> Left,Right;
            Same=FFileHelper::LoadFileToArray(Left,*(A.Root/TEXT("blocks.bin.part"))) &&
                FFileHelper::LoadFileToArray(Right,*(B.Root/TEXT("blocks.bin.part"))) && Left==Right;
        }
        for (const FClip* Clip:{&A,&B})
            if (Clip->bCreated && !IFileManager::Get().DeleteDirectory(*Clip->Root,false,true)) Same=false;
        if (!Same) return false;
    }
    return true;
}

static void Run(const FChunk& Source,FEncode Encode)
{
    int32 Peers=0,Reports=0,Changes=0;
    int64 C1=0,C2=0;
    for (const auto& E:Source.Rows)
    {
        if (E.Track==TEXT("peers")) ++Peers;
        if (E.Track==TEXT("adapters") && E.Detail && E.Detail->HasField(TEXT("through_tick")) &&
            E.Detail->GetStringField(TEXT("name"))==TEXT("test.stress")) ++Changes;
        if (E.Track==TEXT("adapters") && E.Detail && E.Detail->HasField(TEXT("through_tick")) &&
            E.Detail->GetStringField(TEXT("name"))==TEXT("test.seat") && E.View==ECaptureView::Both)
        {
            ++Reports;
            const auto Seat=E.Detail->GetStringField(TEXT("peer"));
            const int64 Span=int64(E.Detail->GetNumberField(TEXT("through_tick")))-E.Tick+1;
            if (Seat==TEXT("@c1")) C1+=Span;
            if (Seat==TEXT("@c2")) C2+=Span;
        }
    }
    UE_LOG(LogTemp,Display,TEXT("PW_PACK_SOURCE rows=%d peers=%d reports=%d changes=%d ticks=%lld/%lld seconds=%.4f"),
        Source.Rows.Num(),Peers,Reports,Changes,C1,C2,Source.End-Source.Start);
    if (!Peers || C1<=20 || C2<=20 || Changes<C1+C2 || Source.End-Source.Start<1.95) return;
    FChunk Block;
    Block.Start=Source.Start;
    Block.End=Source.End;
    Block.Possession=Source.Possession;
    Block.Generic=Source.Generic;
    Block.NoBody=Source.NoBody;
    Block.Rows=Source.Rows;
    Block.Keys=Source.Keys;
    Block.Held=Source.Held;
    Block.Pad=Source.Pad;
    static_cast<FTrackLosses&>(Block)=Source;
    if (Source.ManualLoss) Block.ManualLoss=MakeUnique<FTrackLosses>(*Source.ManualLoss);
    const double Cut=Block.Start+.7;
    FChunk Empty;
    bool Exact=EqualOutput(Empty,0,Encode) && EqualOutput(Block,Block.Start,Encode) && EqualOutput(Block,Cut,Encode);

    // The index credit and retained metadata are still resident after the rows are released.
    const int64 Fixed=Source.OwnBytes()+Source.IndexCost();
    int64 Total=0;
    double Peak=0;
    TArray<FPackedRows> History;
    History.Reserve(300);
    for (int32 I=0; I<300; ++I)
    {
        FPackedRows& Packed=History.AddDefaulted_GetRef();
        const double Before=FPlatformTime::Seconds();
        if (!PackRows(Block.Rows,Packed)) { Exact=false; break; }
        Peak=FMath::Max(Peak,1000*(FPlatformTime::Seconds()-Before));
        Total+=Fixed+Packed.Bytes.GetAllocatedSize()+Packed.Names.GetAllocatedSize();
        for (auto& Row:Block.Rows)
        {
            Row.Time+=2;
            Row.Sim+=2;
            if (Row.Last) Row.Last+=2;
        }
    }
    Total+=History.GetAllocatedSize();

    // Supplement the real sample with deterministic boundary cases, outside the size measurement.
    Block.Rows=Source.Rows;
    Block.Keys.Add(TEXT("J"));
    Block.Held.Add(TEXT("Move"),FVector::ForwardVector);
    Block.Pad.Add(TEXT("Gamepad_LeftX"),.5f);
    for (auto View:{ECaptureView::Rolling,ECaptureView::Manual})
    {
        auto& E=Block.Rows.AddDefaulted_GetRef();
        E.Track=TEXT("diagnostics"); E.Kind=TEXT("warning"); E.Source=TEXT("process_log");
        E.Action=View==ECaptureView::Rolling ? TEXT("CaseProbe") : TEXT("caseprobe");
        E.View=View; E.Time=Block.End-.2; E.Last=Block.End-.1; E.Count=3;
        E.Seq=Source.Rows.Last().Seq+Block.Rows.Num();
        E.Detail=MakeShared<FJsonObject>();
        E.Detail->SetStringField(TEXT("message"),TEXT("Проверка 日本語"));
        E.Detail->SetNumberField(TEXT("value"),1.0/3);
    }
    Exact &= EqualOutput(Block,Cut,Encode);
    const bool Pass=Exact && Total<22ll*1024*1024 && Peak<40 && History.Num()==300;
    UE_LOG(LogTemp,Display,TEXT("PW_PACK_TRIAL %s exact=%d chunks=%d bytes=%lld peak_ms=%.3f"),
        Pass ? TEXT("PASS") : TEXT("FAIL"),int32(Exact),History.Num(),Total,Peak);
}
}
