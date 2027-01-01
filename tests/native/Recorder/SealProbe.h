// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "HAL/PlatformFileManager.h"
#include "Misc/Crc.h"

// Disposable timing trial only. One producer per trace. Neither trace is replay input.
namespace PawnWire::SealProbe
{
inline bool Line(IFileHandle* File,const FString& Text)
{
    const FString Row=Text+TEXT("\n");
    FTCHARToUTF8 Bytes(*Row);
    return File && File->Write(reinterpret_cast<const uint8*>(Bytes.Get()),Bytes.Length());
}

inline IFileHandle* Trace(const TCHAR* Name)
{
    return FPlatformFileManager::Get().GetPlatformFile().OpenWrite(
        *(FClipWriter::Directory()/Name),false,true);
}

inline FString& Accepted()
{
    static FString Ids;
    return Ids;
}

inline void Admission(int64 Seq)
{
    Accepted().Appendf(TEXT(" %lld"),Seq);
}

inline void Game(const FString& Event)
{
    static TUniquePtr<IFileHandle> File(Trace(TEXT("producer.txt")));
    static double Cost=0;
    const double Start=FPlatformTime::Seconds();
    if (!Accepted().IsEmpty())
    {
        Line(File.Get(),TEXT("ids")+Accepted());
        Accepted().Reset();
    }
    Line(File.Get(),Event);
    Cost+=FPlatformTime::Seconds()-Start;
    if (Event.StartsWith(TEXT("done"))) Line(File.Get(),FString::Printf(TEXT("trace_s %.9f"),Cost));
}

inline void Worker(const TCHAR* Phase,const FClip& C,int32 Ordinal)
{
    static TUniquePtr<IFileHandle> File(Trace(TEXT("writer.txt")));
    Line(File.Get(),FString::Printf(TEXT("%s %s %d %.9f %lld"),Phase,*C.Id,Ordinal,
        FPlatformTime::Seconds(),C.DataBytes));
}

// A checked append after the normal manual data flush. Only the fixture's single
// diagnostics gap is supported. Refuse any other loss instead of hiding it.
inline void Commit(FClip& C,int64 Before,int32 Records,uint32 DataCrc)
{
    const int32 Ordinal=++C.ProbeOrdinal;
    if (Ordinal==1)
        C.ProbeJournal.Reset(FPlatformFileManager::Get().GetPlatformFile().OpenWrite(*(C.Root/TEXT("probe.part"))));
    const auto* Gap=C.LossWindows.Find(TEXT("diagnostics"));
    const FString Body=FString::Printf(TEXT("P0 %s %d %lld %lld %d %08x %.9f %d %.9f %s"),
        *C.Id,Ordinal,Before,C.DataBytes,Records,DataCrc,C.CutAt-C.Start,C.Gaps.FindRef(TEXT("diagnostics")),
        Gap ? Gap->First-C.Start : 0.,Gap ? *Gap->Reason.ToString() : TEXT("-"));
    FTCHARToUTF8 Bytes(*Body);
    const uint32 Crc=FCrc::MemCrc32(Bytes.Get(),Bytes.Length());
    const bool Ok=C.Gaps.Num()==(Gap ? 1 : 0) && (!Gap || C.Gaps.FindRef(TEXT("diagnostics"))==1) &&
        Line(C.ProbeJournal.Get(),Body+FString::Printf(TEXT(" %08x"),Crc));
    Worker(Ok ? TEXT("ack") : TEXT("failed"),C,Ordinal);
}
}
