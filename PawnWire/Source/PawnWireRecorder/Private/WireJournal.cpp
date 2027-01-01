// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "WireJournal.h"
#if PW_TEST_HOST
#include "WireRecovery.h"
#endif
#include "PlayState.h"
#include "Algo/AllOf.h"
#include "WireRecorder.h"
#include "WireJson.h"
#include "Windows/WindowsHWrapper.h"
#include "Misc/Crc.h"
#include "Hash/CityHash.h"
#include "WireReservation.h"
#include "Misc/FileHelper.h"
#include "HAL/FileManager.h"
#include "Serialization/MemoryReader.h"
THIRD_PARTY_INCLUDES_START
#include <zlib.h>
THIRD_PARTY_INCLUDES_END

namespace PawnWire::Journal
{
// Little-endian Windows. CRC covers every field before it and the exact UTF-8 body.
struct FEnvelope
{
    uint32 Magic=0x314a5750; // PWJ1
    uint16 Version=1, Kind=0;
    FGuid Generation;
    uint32 Sequence=0, Length=0, Crc=0;
};
static_assert(sizeof(FEnvelope)==36);
static constexpr int32 MaxFrame=65536, MaxJournal=16*1024*1024, MaxRecord=8*1024*1024;
static uint32 Check(const FEnvelope& H,const uint8* Body)
{
    return FCrc::MemCrc32(Body,H.Length,FCrc::MemCrc32(&H,STRUCT_OFFSET(FEnvelope,Crc)));
}

static FString Native(FString Path)
{
    Path=FPaths::ConvertRelativePathToFull(Path);
    FPaths::MakePlatformFilename(Path);
    return Path;
}

FString ProjectIdentity()
{
    return Native(FPaths::GetProjectFilePath()).ToLower();
}

bool CreateFolder(const FString& Root)
{
    const FString Parent=FPaths::GetPath(Root);
    if (!IFileManager::Get().MakeDirectory(*Parent,true)) return false;
    for (const auto& Path:{Parent,FPaths::GetPath(Parent)})
        if (!Storage::Plain(*Native(Path))) return false;
    return Storage::NewFolder(*Native(Root));
}

FLease::~FLease()
{
    Release();
}

void FLease::Release()
{
    if (Space) Space->Release();
}

FString FLease::Reserve(int64 Extent)
{
    if (Segment) return Extent<=Storage::HistoryLimit ? FString() : FString(TEXT("quota"));
    switch (Space->Grow(Extent,Quota,Free))
    {
    case Storage::Result::Ok: return {};
    case Storage::Result::Quota: return TEXT("quota");
    case Storage::Result::Space: return TEXT("disk_full");
    case Storage::Result::Busy: return TEXT("storage_busy");
    case Storage::Result::Identity: return TEXT("storage_identity_changed");
    case Storage::Result::Permission: return TEXT("permission_denied");
    case Storage::Result::Conflict: return TEXT("destination_conflict");
    default: return TEXT("storage_unknown");
    }
}

Storage::Result FLease::Retire()
{
    return Space->Retire();
}

bool FLease::Append(uint16 Kind,const FData& Body,int64 Held)
{
    if (Failed || (!Segment && !Space->Open() && Space->Header.Kind!=3)) return false;
    Failed=true;
    FString Text;
    auto Writer=TJsonWriterFactory<TCHAR,TCondensedJsonPrintPolicy<TCHAR>>::Create(&Text);
    if (!FJsonSerializer::Serialize(Body.ToSharedRef(),Writer) || Text.Len()>MaxFrame) return false;
    FTCHARToUTF8 Utf8(*Text);
    const int64 Size=int64(sizeof(FEnvelope))+Utf8.Length();
    if (Utf8.Length()>MaxFrame || Size>MaxJournal-Bytes || !Reserve(Bytes+Size+Held).IsEmpty()) return false;
    FEnvelope H;
    H.Generation=Generation;
    H.Sequence=Sequence;
    H.Kind=Kind;
    H.Length=Utf8.Length();
    const auto* Raw=reinterpret_cast<const uint8*>(Utf8.Get());
    H.Crc=Check(H,Raw);
    FBytes Frame;
    Frame.Reserve(int32(Size));
    Frame.Append(reinterpret_cast<const uint8*>(&H),sizeof(H));
    Frame.Append(Raw,H.Length);
    if (Segment) { Frames.Append(Frame); Bytes+=Frame.Num(); }
    else if (!Space->Append(Bytes,Frame.GetData(),Frame.Num(),Bytes)) return false;
    ++Sequence;
    Failed=false;
    return true;
}

double InSeconds(int64 Us)
{
    return FCString::Atod(*FString::Printf(TEXT("%lld.%06lld"),Us/1000000,Us%1000000));
}

int64 Micros(double SecondsValue)
{
    return FMath::RoundToInt64(FCString::Atod(*FString::Printf(TEXT("%.6f"),SecondsValue))*1e6);
}

void Start(FClip& C,int64 Quota,int64 Free,bool History,FGuid Generation,int64 Tail)
{
    C.JournalLease=MakeShared<FLease>();
    auto& J=*C.JournalLease;
    J.Space=MakeShared<Storage::Reservation>();
    J.Space->Root=*Native(FPaths::GetPath(C.Root));
    J.Space->Folder=*Native(C.Root);
    J.Quota=Quota;
    J.Free=Free;
    J.Generation=History ? Generation : FGuid::NewGuid();
    J.Space->Header.Kind=History ? 3 : 1;
    FMemory::Memcpy(J.Space->Header.Generation,&J.Generation,16);
    J.Bytes=sizeof(Storage::Prefix);
    if (!History) C.Error=J.Reserve(J.Bytes);
    if (!C.Error.IsEmpty()) return;
    auto Header=Identity(C);
    Header->SetStringField(TEXT("identity"),ProjectIdentity());
    Header->SetStringField(TEXT("captured_utc"),C.CapturedUtc);
    Header->SetNumberField(TEXT("start"),C.Start);
    Header->SetBoolField(TEXT("keys"),C.bKeys);
    if (History) Header->SetNumberField(TEXT("history_version"),1);
    else if (C.Mode!=TEXT("Manual"))
    {
        auto Save=MakeShared<FJsonObject>();
        Save->SetNumberField(TEXT("pressed"),Micros(C.Press-C.Start));
        Save->SetNumberField(TEXT("history"),C.RequestedSeconds);
        Save->SetNumberField(TEXT("tail"),C.Tail);
        Save->SetBoolField(TEXT("after_play"),C.bAfterPlay);
        Save->SetNumberField(TEXT("marker"),C.MarkerSeq);
        Header->SetObjectField(TEXT("save"),Save);
    }
    J.Failed=false;
    J.Append(1,Header,Tail);
}

void Commit(FClip& C,double From,int64 Before,int32 Count,uint32 Headers,bool Press,int64 Held)
{
    auto& J=*C.JournalLease;
    if (J.Failed) return;
    auto Seal=MakeShared<FJsonObject>();
    Seal->SetNumberField(TEXT("from"),Micros(FMath::Max(0.,From-C.Start)));
    Seal->SetNumberField(TEXT("to"),Micros(C.CutAt-C.Start));
    if (Press) Seal->SetBoolField(TEXT("press"),true);
    Seal->SetNumberField(TEXT("before"),Before);
    Seal->SetNumberField(TEXT("bytes"),C.DataBytes);
    Seal->SetNumberField(TEXT("records"),Count);
    Seal->SetNumberField(TEXT("headers"),Headers);
    Seal->SetBoolField(TEXT("pawns"),C.NeedsPawnSchema || C.Policy.IsValid());
    // Folding warnings loses producer order at the 32-kind cutoff. Keep that
    // bounded counter map and the original millisecond rounding for new points.
    Seal->SetObjectField(TEXT("facts"),Producer(C,C.CutAt));
    FValues Points;
    for (int32 I=J.Points; I<C.Timeline.Num(); ++I)
    {
        const auto& Point=C.Timeline[I]->AsObject();
        FValues Pair{Point->TryGetField(TEXT("id")),Point->TryGetField(TEXT("s"))};
        Points.Add(MakeShared<FJsonValueArray>(MoveTemp(Pair)));
    }
    Seal->SetArrayField(TEXT("points"),Points);
    if (J.Append(2,Seal,Held))
    {
        J.Points=C.Timeline.Num();
        J.Committed=C.DataBytes;
    }
}

void Complete(FClip& C,const FData& Manifest,int64 Size,const FString& Crc,int64 Held)
{
    auto& J=*C.JournalLease;
    // A metadata-only save may contain known losses but no data file to finalize.
    if (J.Failed || J.Sequence<2 || !C.DataBytes) return;
    auto End=MakeShared<FJsonObject>();
    End->SetNumberField(TEXT("bytes"),C.DataBytes);
    End->SetNumberField(TEXT("last"),J.Sequence-1);
    End->SetNumberField(TEXT("length"),Size);
    End->SetStringField(TEXT("crc"),Crc);
    End->SetStringField(TEXT("reason"),Field(Manifest,TEXT("ended_early")));
    J.Append(3,End,Held);
}

bool Published(const FClip& C,int64 Size,const FString& Crc)
{
    FBytes Bytes;
    const FString Path=C.Root/TEXT("manifest.json");
    return Size>0 && Size<=MaxRecord && IFileManager::Get().FileSize(*Path)==Size &&
        FFileHelper::LoadFileToArray(Bytes,*Path) && Bytes.Num()==Size &&
        FString::Printf(TEXT("%08x"),FCrc::MemCrc32(Bytes.GetData(),Bytes.Num()))==Crc;
}

// Reject duplicate keys before FJsonSerializer can overwrite one. Bound token
// count as well as depth, even for a short stream of empty arrays.
bool Decode(const FBytes& Raw,FData& Out)
{
    if (Raw.IsEmpty() || Raw.Contains(0)) return false;
    FString Text;
    {
        FUTF8ToTCHAR Decoded(reinterpret_cast<const ANSICHAR*>(Raw.GetData()),Raw.Num());
        Text=FString(Decoded.Length(),Decoded.Get());
        FTCHARToUTF8 Back(*Text);
        if (Back.Length()!=Raw.Num() || FMemory::Memcmp(Back.Get(),Raw.GetData(),Raw.Num())) return false;
    }
    TSharedPtr<TJsonReader<>> Reader=TJsonReaderFactory<>::Create(Text);
    TArray<TSet<FString>> Fields;
    TArray<bool> Objects;
    EJsonNotation Token;
    int32 Tokens=0;
    while (Reader->ReadNext(Token))
    {
        if (++Tokens>500000 || Token==EJsonNotation::Error) return false;
        if (Token==EJsonNotation::ObjectEnd || Token==EJsonNotation::ArrayEnd)
        {
            if (Fields.IsEmpty()) return false;
            Fields.Pop();
            Objects.Pop();
            continue;
        }
        if (!Objects.IsEmpty() && Objects.Last())
        {
            const FString& Name=Reader->GetIdentifier();
            if (Fields.Last().Contains(Name)) return false;
            Fields.Last().Add(Name);
        }
        if (Token==EJsonNotation::ObjectStart || Token==EJsonNotation::ArrayStart)
        {
            if (Fields.Num()>=64) return false;
            Fields.AddDefaulted();
            Objects.Add(Token==EJsonNotation::ObjectStart);
        }
        if (Token==EJsonNotation::Number && !FMath::IsFinite(Reader->GetValueAsNumber())) return false;
    }
    Reader.Reset();
    return Fields.IsEmpty() && ReadJson(Text,Out) && Finite(*Out);
}

static bool Number(const FData& Object,const TCHAR* Key,double& Out)
{
    return Object->HasTypedField<EJson::Number>(Key) && Object->TryGetNumberField(Key,Out) &&
        FMath::IsFinite(Out) && Out>=0 && Out<=4503599627370495.;
}
static bool Integer(const FData& Object,const TCHAR* Key,int64& Out)
{
    double N=0;
    if (!Number(Object,Key,N) || N!=double(int64(N))) return false;
    Out=int64(N);
    return true;
}
static bool Bool(const FData& Object,const TCHAR* Key,bool& Out)
{
    return Object->HasTypedField<EJson::Boolean>(Key) && Object->TryGetBoolField(Key,Out);
}
static bool Time(const FData& Object,const TCHAR* Key,int64& Out)
{
    double Value=0;
    if (!Number(Object,Key,Value) || Value>4503599627.) return false;
    Out=FMath::RoundToInt64(Value*1e6);
    return FMath::Abs(Value-Out/1e6)<1e-9;
}
static bool TrackName(const FString& Name)
{
    static const TSet<FString> Known={TEXT("keys"),TEXT("input"),TEXT("actions"),TEXT("markers"),TEXT("motion"),
        TEXT("aim"),TEXT("contacts"),TEXT("objects"),TEXT("state"),TEXT("gas"),TEXT("anim"),TEXT("fx"),
        TEXT("diagnostics"),TEXT("visuals"),TEXT("actors"),TEXT("environment"),TEXT("adapters"),TEXT("peers"),
        TEXT("peer_input")};
    return Known.Contains(Name);
}

static bool Inflate(const FBytes& Packed,int32 Size,FData& Payload,FString& Damage)
{
    FBytes Raw;
    Raw.SetNumUninitialized(Size+1);
    z_stream Stream{};
    Stream.next_in=const_cast<uint8*>(Packed.GetData());
    Stream.avail_in=Packed.Num();
    Stream.next_out=Raw.GetData();
    Stream.avail_out=Raw.Num();
    if (inflateInit(&Stream)!=Z_OK) return false;
    const bool Valid=inflate(&Stream,Z_FINISH)==Z_STREAM_END && !Stream.avail_in && Stream.total_out==uint32(Size);
    inflateEnd(&Stream);
    Raw.SetNum(Size);
    if (!Valid) return false;
    Damage=TEXT("schema");
    return Decode(Raw,Payload);
}

static bool Policy(const FData& Header,FClip& C)
{
    const FData* Profile=nullptr;
    // A save keeps its history mode as its detail. Only a test host records by hand with Lite.
    if (Field(Header,TEXT("capture_detail"))==TEXT("Lite"))
    {
#if PW_TEST_HOST
        return true;
#else
        return Field(Header,TEXT("mode"))!=TEXT("Manual") && !Header->HasField(TEXT("capture_policy"));
#endif
    }
    if (Field(Header,TEXT("capture_detail"))==TEXT("Full")) return !Header->HasField(TEXT("capture_policy"));
    if (Field(Header,TEXT("capture_detail"))!=TEXT("Custom") ||
        !Header->TryGetObjectField(TEXT("capture_policy"),Profile) || !*Profile) return false;
    C.Policy=*Profile;
    if (C.Policy->Values.Num()!=int32(UE_ARRAY_COUNT(HistoryOptions))+2 ||
        Field(C.Policy,TEXT("markers"))!=TEXT("on") ||
        Field(C.Policy,TEXT("keys"))!=(C.bKeys ? TEXT("on") : TEXT("off"))) return false;
    for (const auto& Option:HistoryOptions)
    {
        const FString Choice=Field(C.Policy,Option.Track);
        if (Choice!=TEXT("off") && Choice!=TEXT("unavailable") && Choice!=Option.Lite && Choice!=Option.Full) return false;
    }
    return true;
}

static bool Allowed(const FClip& C,const FString& Track)
{
    if (!TrackName(Track)) return false;
    if (Track==TEXT("keys")) return !C.FixedKeys || C.bKeys;
    if (!C.Policy) return true;
    const FString Detail=Field(C.Policy,*Track);
    return Detail!=TEXT("off") && Detail!=TEXT("unavailable");
}

// A cumulative loss may widen or merge intervals, never reclaim an old hole.
static bool Covers(const FData& Current,const FData& Prior)
{
    bool WasBounded=false,Bounded=false;
    Bool(Prior,TEXT("at_most"),WasBounded);
    Bool(Current,TEXT("at_most"),Bounded);
    if (WasBounded && !Bounded) return false;
    if (Field(Current,TEXT("reason"))!=Field(Prior,TEXT("reason")) &&
        Field(Current,TEXT("reason"))!=TEXT("multiple")) return false;
    auto Includes=[&](double A,double B){
        const FValues* Ranges=nullptr;
        if (!Current->TryGetArrayField(TEXT("ranges"),Ranges))
            return Current->GetNumberField(TEXT("first"))<=A && B<=Current->GetNumberField(TEXT("last"));
        for (const auto& Span:*Ranges)
            if (Span->AsArray()[0]->AsNumber()<=A && B<=Span->AsArray()[1]->AsNumber()) return true;
        return false;
    };
    const FValues* Old=nullptr;
    if (!Prior->TryGetArrayField(TEXT("ranges"),Old))
        return Includes(Prior->GetNumberField(TEXT("first")),Prior->GetNumberField(TEXT("last")));
    for (const auto& Span:*Old)
        if (!Includes(Span->AsArray()[0]->AsNumber(),Span->AsArray()[1]->AsNumber())) return false;
    return true;
}

static bool FactsValid(const FData& Facts,const FClip& C,int64 End,const FData& Previous)
{
    const FData *Gaps=nullptr,*Windows=nullptr,*Events=nullptr,*Conflicts=nullptr;
    int64 Drops=0;
    if (!Integer(Facts,TEXT("drops"),Drops) || !Facts->TryGetObjectField(TEXT("gaps"),Gaps) ||
        !Facts->TryGetObjectField(TEXT("loss_windows"),Windows) || !Facts->TryGetObjectField(TEXT("events"),Events) ||
        (*Events)->Values.Num()>32 || (*Gaps)->Values.Num()!=(*Windows)->Values.Num()) return false;
    if (Previous)
    {
        for (const auto& Pair:Previous->GetObjectField(TEXT("events"))->Values)
        {
            int64 Count=0;
            if (!Integer(*Events,*Pair.Key,Count) || Count<Pair.Value->AsNumber()) return false;
        }
        const FData* Old=nullptr;
        if (Previous->TryGetObjectField(TEXT("action_name_conflicts"),Old))
        {
            const FData* Current=nullptr;
            if (!Facts->TryGetObjectField(TEXT("action_name_conflicts"),Current)) return false;
            for (const auto& Pair:(*Old)->Values)
            {
                const FData* Entry=nullptr;
                const FValues* Names=nullptr;
                bool More=false;
                const auto& Prior=Pair.Value->AsObject();
                const auto& Before=Prior->GetArrayField(TEXT("names"));
                if (!(*Current)->TryGetObjectField(Pair.Key,Entry) || !(*Entry)->TryGetArrayField(TEXT("names"),Names) ||
                    Names->Num()<Before.Num() || !Bool(*Entry,TEXT("more"),More) ||
                    (!More && Prior->GetBoolField(TEXT("more")))) return false;
                for (int32 I=0; I<Before.Num(); ++I)
                    if ((*Names)[I]->Type!=EJson::String || (*Names)[I]->AsString()!=Before[I]->AsString()) return false;
            }
        }
    }
    if (Previous)
        for (const auto& Pair:Previous->GetObjectField(TEXT("gaps"))->Values)
        {
            int64 Count=0;
            if (!Integer(*Gaps,*Pair.Key,Count) || Count<Pair.Value->AsNumber()) return false;
        }
    for (const auto& Pair:(*Gaps)->Values)
    {
        int64 Count=0,First=0,Last=0;
        const FData* Window=nullptr;
        if (!Allowed(C,FString(Pair.Key)) || !Integer(*Gaps,*Pair.Key,Count) || Count<=0 || Count>Drops ||
            !(*Windows)->TryGetObjectField(Pair.Key,Window) || !Time(*Window,TEXT("first"),First) ||
            !Time(*Window,TEXT("last"),Last) || First>Last || Last>End) return false;
        Drops-=Count;
        static const TSet<FString> Reasons={TEXT("frame_limit"),TEXT("track_limit"),TEXT("incident_limit"),
            TEXT("block_rows"),TEXT("block_bytes"),TEXT("multiple"),TEXT("window_boundary"),TEXT("recording_limit")};
        if (!Reasons.Contains(Field(*Window,TEXT("reason"))) ||
            ((*Window)->HasField(TEXT("at_most")) && !(*Window)->HasTypedField<EJson::Boolean>(TEXT("at_most")))) return false;
        if ((*Window)->HasField(TEXT("ranges")))
        {
            const FValues* Ranges=nullptr;
            if (!(*Window)->TryGetArrayField(TEXT("ranges"),Ranges) || Ranges->IsEmpty() || Ranges->Num()>16) return false;
            int64 Prior=-1;
            for (const auto& Range:*Ranges)
            {
                const FValues* Bounds=nullptr;
                if (!Range->TryGetArray(Bounds) || Bounds->Num()!=2 || (*Bounds)[0]->Type!=EJson::Number ||
                    (*Bounds)[1]->Type!=EJson::Number) return false;
                const double A=(*Bounds)[0]->AsNumber(), B=(*Bounds)[1]->AsNumber();
                if (A<0 || A>B || B>InSeconds(End)) return false;
                const int64 Left=FMath::RoundToInt64(A*1e6);
                if (Prior<0 ? Left!=First : Left<=Prior) return false;
                Prior=FMath::RoundToInt64(B*1e6);
            }
            if (Prior!=Last) return false;
        }
        const FData* PriorWindow=nullptr;
        if (Previous && Previous->GetObjectField(TEXT("loss_windows"))->TryGetObjectField(Pair.Key,PriorWindow) &&
            !Covers(*Window,*PriorWindow)) return false;
    }
    if (Drops) return false;
    for (const auto& Pair:(*Events)->Values)
    {
        int64 Count=0;
        if (Pair.Key.IsEmpty() || !Integer(*Events,*Pair.Key,Count) || Count<1 || Count>MAX_int32) return false;
    }
    if (Facts->HasField(TEXT("action_name_conflicts")))
    {
        if (!Facts->TryGetObjectField(TEXT("action_name_conflicts"),Conflicts)) return false;
        for (const auto& Pair:(*Conflicts)->Values)
        {
            const FData* Entry=nullptr;
            const FValues* Names=nullptr;
            bool More=false;
            if ((Pair.Key!=TEXT("actions") && Pair.Key!=TEXT("peer_input")) || !Allowed(C,FString(Pair.Key)) ||
                !Pair.Value->TryGetObject(Entry) || !Bool(*Entry,TEXT("more"),More) ||
                !(*Entry)->TryGetArrayField(TEXT("names"),Names) || Names->Num()>8) return false;
            for (const auto& Name:*Names)
                if (Name->Type!=EJson::String || Name->AsString().IsEmpty() || Name->AsString().Len()>64) return false;
        }
    }
    return Facts->Values.Num()==(Conflicts ? 5 : 4);
}

static bool Baseline(const FData& Payload,const FString& Track)
{
    for (const auto* Key:{TEXT("held"),TEXT("axes")})
    {
        if (!Payload->HasField(Key)) continue;
        const FData* Values=nullptr;
        const bool Axes=FCString::Strcmp(Key,TEXT("axes"))==0;
        if ((Track!=TEXT("keys") && (Axes || Track!=TEXT("actions"))) ||
            !Payload->TryGetObjectField(Key,Values) || (*Values)->Values.Num()>512) return false;
        for (const auto& Pair:(*Values)->Values)
        {
            if (Pair.Key.IsEmpty()) return false;
            if (Axes) { if (Pair.Value->Type!=EJson::Number) return false; }
            else if (Track==TEXT("keys"))
            {
                if (Pair.Value->Type!=EJson::Boolean || !Pair.Value->AsBool()) return false;
            }
            else
            {
                const FValues* Vector=nullptr;
                if (!Pair.Value->TryGetArray(Vector) || Vector->Num()!=3) return false;
                for (const auto& N:*Vector) if (N->Type!=EJson::Number) return false;
            }
        }
    }
    int64 Owner=0;
    const FString Kind=Field(Payload,TEXT("body_kind"));
    if (Payload->HasField(TEXT("possession")) || Payload->HasField(TEXT("body_kind")))
        return (Track==TEXT("keys") || Track==TEXT("input") || Track==TEXT("actions") || Track==TEXT("motion")) &&
            Integer(Payload,TEXT("possession"),Owner) && Owner>0 &&
            (Kind==TEXT("pawn") || Kind==TEXT("none") || Kind==TEXT("character"));
    return true;
}

// What one verified row may contribute to FEvidence, kept until its whole checkpoint is accepted.
struct FNote : FCited
{
    enum class EState : uint8 { None, Value, Forget, ForgetAll };
    FString Group;              // The track, and the other track which caused the row.
    int64 Last=0,Tick=0,Through=-1;
    uint64 Subject=0,Value=0;
    EState State=EState::None;
    bool Routine=false;
};

struct FGroup
{
    int64 From=0,To=0,Limit=0,MaxSeq=0,Possession=-1,Marker=0,Pressed=0;
    int64 StopSeq=0,StopTime=0;
    bool Press=false;
    FString BodyKind;
    uint32 Headers=0;
    TSet<int64> Ids;
    TSet<FString> Tracks;
    TMap<int64,FData> Points;
    TArray<double> Exact;
    TArray<FBlockIndex> Index;
    TArray<FNote> Notes;
    TArray<TTuple<int64,FName,int32>> Events;
};

// One spelling for equal values, whatever the order of their fields.
static void Spell(const FJsonValue& Value,FString& Out)
{
    if (Value.Type==EJson::Object)
    {
        TMap<FString,TSharedPtr<FJsonValue>> Fields;
        for (const auto& Pair:Value.AsObject()->Values) Fields.Add(FString(*Pair.Key),Pair.Value);
        TArray<FString> Keys;
        Fields.GetKeys(Keys);
        Keys.Sort([](const FString& A,const FString& B){ return A.Compare(B,ESearchCase::CaseSensitive)<0; });
        Out+=TEXT("{");
        for (const auto& Key:Keys)
        {
            Out+=FString::Printf(TEXT("%d:"),Key.Len())+Key;
            Spell(*Fields[Key],Out);
        }
        Out+=TEXT("}");
    }
    else if (Value.Type==EJson::Array)
    {
        Out+=TEXT("[");
        for (const auto& Item:Value.AsArray()) Spell(*Item,Out);
        Out+=TEXT("]");
    }
    else if (Value.Type==EJson::Number)
        Out+=Value.AsNumber()==0 ? FString(TEXT("n0;")) : FString::Printf(TEXT("n%.17g;"),Value.AsNumber());    // -0 is 0.
    else if (Value.Type==EJson::Boolean) Out+=Value.AsBool() ? TEXT("t") : TEXT("f");
    else if (Value.Type==EJson::String) Out+=FString::Printf(TEXT("s%d:"),Value.AsString().Len())+Value.AsString();
    else Out+=TEXT("0");
}

static uint64 Mark(const FData& Source,std::initializer_list<const TCHAR*> Keys)
{
    FString Text;
    for (const TCHAR* Key:Keys)
    {
        const auto Value=Source->TryGetField(Key);
        Text+=Key;
        if (Value) Spell(*Value,Text); else Text+=TEXT("-");
    }
    return CityHash64(reinterpret_cast<const char*>(*Text),Text.Len()*sizeof(TCHAR));
}

// Say which state a row observed, if it is one that a later row can be compared with. cli/clips.py observed_state
// repeats these rules on the two rows which are cited.
static void Observe(const FData& Row,const FData* Detail,FNote& N)
{
    const bool Whole=!Row->HasField(TEXT("invalid"));
    auto Set=[&](uint64 Subject,uint64 Value,bool Comparable){
        N.Subject=Subject;
        N.Value=Value;
        N.State=Comparable && Whole ? FNote::EState::Value : FNote::EState::Forget;
    };
    if (N.Track==TEXT("actions"))
    {
        if (N.Kind==TEXT("value")) Set(Mark(Row,{TEXT("action")}),Mark(Row,{TEXT("value")}),Row->HasField(TEXT("value")));
        // A reset, a new mapping or a shared name ends what was known of this action, or of them all.
        else if (Row->HasField(TEXT("action"))) Set(Mark(Row,{TEXT("action")}),0,false);
        else N.State=FNote::EState::ForgetAll;
        return;
    }
    if (!Detail) return;
    const FData& D=*Detail;
    if (N.Track==TEXT("objects"))
    {
        auto State=MakeShared<FJsonObject>();
        State->Values=D->Values;
        for (auto Key:{TEXT("object"),TEXT("class"),TEXT("asset"),TEXT("uid"),TEXT("lifetime"),TEXT("owner"),
            TEXT("related"),TEXT("package_dirty"),TEXT("class_dirty"),TEXT("pos")}) State->RemoveField(Key);
        auto All=MakeShared<FJsonObject>();
        All->SetObjectField(TEXT("state"),State);
        Set(Mark(D,{TEXT("object"),TEXT("class"),TEXT("uid"),TEXT("lifetime")}),Mark(All,{TEXT("state")}),
            D->HasField(TEXT("object")) && D->HasField(TEXT("lifetime")));
    }
    else if (N.Track==TEXT("adapters") && N.Kind==TEXT("snapshot"))
    {
        bool Truncated=false,Clipped=false;
        D->TryGetBoolField(TEXT("truncated"),Truncated);
        D->TryGetBoolField(TEXT("clipped"),Clipped);
        if (D->HasField(TEXT("through_tick")) && !Integer(D,TEXT("through_tick"),N.Through)) Clipped=true;
        Set(Mark(D,{TEXT("name"),TEXT("peer"),TEXT("world"),TEXT("generation")}),Mark(D,{TEXT("fields")}),
            Field(D,TEXT("status"))==TEXT("ok") && !Truncated && !Clipped && D->HasTypedField<EJson::Object>(TEXT("fields")));
    }
    else if (N.Track==TEXT("adapters") && N.Kind==TEXT("fact"))
        Set(Mark(D,{TEXT("name"),TEXT("peer"),TEXT("world"),TEXT("pawn"),TEXT("schema"),TEXT("version")}),
            Mark(D,{TEXT("fields")}),D->HasTypedField<EJson::Object>(TEXT("fields")));
    else if ((N.Track==TEXT("state") || N.Track==TEXT("gas") || N.Track==TEXT("environment")) &&
        (N.Kind==TEXT("state") || N.Kind==TEXT("change")))
        Set(Mark(D,{TEXT("object"),TEXT("field")}),Mark(D,{TEXT("value")}),D->HasField(TEXT("value")));
}

static void Note(const FData& Row,const FData* Detail,const FString& Track,const FString& Kind,int64 Seq,int64 At,
    int64 Last,int64 Tick,FGroup& Group)
{
    // The Reader compares the kind with the row's, and folds case by other rules outside ASCII.
    if (Kind.Len()>64 || !Algo::AllOf(Kind,[](TCHAR Ch){ return Ch<128; })) return;
    FNote N;
    N.Seq=Seq;
    N.At=At;
    N.Last=FMath::Max(At,Last);
    N.Tick=Tick;
    N.Block=Group.Index.Num();
    N.Track=N.Group=Track;
    N.Kind=Kind;
    // Sharing without markers hides the snapshots which a marker caused. A contact's are treated alike.
    if (Track==TEXT("objects"))
        N.Group+=Kind==TEXT("save") || Kind==TEXT("stop") || Kind==TEXT("bookmark") ? TEXT("/markers") :
            Kind==TEXT("incident") ? TEXT("/contacts") : TEXT("");
    for (auto Name:{TEXT("sample"),TEXT("snapshot"),TEXT("travel"),TEXT("axis"),TEXT("value"),TEXT("probe"),TEXT("state")})
        N.Routine|=Kind==Name;
    Observe(Row,Detail,N);
    if (!N.Routine || N.State!=FNote::EState::None) Group.Notes.Add(MoveTemp(N));
}

static bool Lost(const FData& Facts,const FString& Track,int64 From,int64 To)
{
    const FData* Window=nullptr;
    const FValues* Ranges=nullptr;
    if (!Facts->GetObjectField(TEXT("loss_windows"))->TryGetObjectField(Track,Window)) return false;
    auto Meets=[&](double First,double Last){
        return From<=FMath::RoundToInt64(Last*1e6) && To>=FMath::RoundToInt64(First*1e6);
    };
    if (!(*Window)->TryGetArrayField(TEXT("ranges"),Ranges))
        return Meets((*Window)->GetNumberField(TEXT("first")),(*Window)->GetNumberField(TEXT("last")));
    for (const auto& Span:*Ranges)
        if (Meets(Span->AsArray()[0]->AsNumber(),Span->AsArray()[1]->AsNumber())) return true;
    return false;
}

// The last known state of each subject. Scratch of one replay.
struct FPast
{
    TMap<FString,TMap<uint64,FNote>> Groups;
    int64 Possession=-1;
};

// Only for a checkpoint which was accepted as a whole.
static void Merge(FGroup& G,const FData& Facts,int32 FirstBlock,FPast& Past,FEvidence& Out)
{
    if (G.Possession>=0)
    {
        if (Past.Possession>=0 && Past.Possession!=G.Possession) Past.Groups.Reset();
        Past.Possession=G.Possession;
    }
    for (auto& N:G.Notes)
    {
        N.Block+=FirstBlock;
        if (!N.Routine)
        {
            auto& List=Out.Recent.FindOrAdd(N.Group);
            List.RemoveAll([&](const FCited& Old){ return Old.Kind==N.Kind; });
            List.Add(N);
            if (List.Num()>2) List.RemoveAt(0);
            if (N.Track==TEXT("diagnostics") && (N.Kind==TEXT("error") || N.Kind==TEXT("blueprint"))) Out.Fault=N;
        }
        if (N.State==FNote::EState::None) continue;
        auto& Known=Past.Groups.FindOrAdd(N.Group);
        if (N.State==FNote::EState::ForgetAll) { Known.Reset(); continue; }
        if (N.State==FNote::EState::Forget) { Known.Remove(N.Subject); continue; }
        if (const auto* Old=Known.Find(N.Subject))
        {
            const bool Next=Old->Through<0 ? N.Through<0 : N.Through>=0 && Old->Through+1==N.Tick;
            if (Next && Old->Value!=N.Value && Old->Last<=N.At && !Lost(Facts,N.Track,Old->At,N.At))
                Out.Changes.Add(N.Group,TPair<FCited,FCited>(*Old,N));
        }
        else if (Known.Num()>=512) Known.Reset();
        Known.Add(N.Subject,N);
    }
}

FData FEvidence::Json(const FData& State) const
{
    auto Cite=[](const FCited& Row){
        auto Item=MakeShared<FJsonObject>();
        Item->SetNumberField(TEXT("seq"),Row.Seq);
        Item->SetNumberField(TEXT("s"),InSeconds(Row.At));
        Item->SetStringField(TEXT("track"),Row.Track);
        Item->SetStringField(TEXT("event"),Row.Kind);
        Item->SetNumberField(TEXT("block"),Row.Block);
        return MakeShared<FJsonValueObject>(Item);
    };
    TArray<FCited> Rows;
    for (const auto& Pair:Recent)
    {
        auto List=Pair.Value;
        if (Pair.Key==TEXT("diagnostics") && Fault.Seq &&
            !List.ContainsByPredicate([&](const FCited& Row){ return Row.Seq==Fault.Seq; })) List[0]=Fault;
        Rows.Append(MoveTemp(List));
    }
    Rows.Sort([](const FCited& A,const FCited& B){ return A.Seq<B.Seq; });
    TArray<TPair<FCited,FCited>> Pairs;
    // A later checkpoint can report a loss which lies between two rows of earlier ones.
    for (const auto& Pair:Changes)
        if (!Lost(State,Pair.Value.Key.Track,Pair.Value.Key.At,Pair.Value.Value.At)) Pairs.Add(Pair.Value);
    Pairs.Sort([](const auto& A,const auto& B){ return A.Value.Seq<B.Value.Seq; });
    FValues Examples,Differences;
    for (const auto& Row:Rows) Examples.Add(Cite(Row));
    for (const auto& Pair:Pairs) Differences.Add(MakeShared<FJsonValueArray>(FValues{Cite(Pair.Key),Cite(Pair.Value)}));
    auto Out=MakeShared<FJsonObject>();
    Out->SetArrayField(TEXT("recent"),Examples);
    Out->SetArrayField(TEXT("changes"),Differences);
    return Out;
}

static bool InspectRow(const FData& Row,const FString& Track,int64 Seq,FGroup& Group,FClip& C)
{
    const FString Kind=Field(Row,TEXT("event")).ToLower(), Source=Field(Row,TEXT("source")).ToLower();
    const FString Key=Field(Row,TEXT("key"));
    int64 At=0,Last=0,Count=1;
    int64 Tick=0;
    if (!Row->HasTypedField<EJson::String>(TEXT("event")) || !Row->HasTypedField<EJson::String>(TEXT("source")) ||
        !Integer(Row,TEXT("tick"),Tick) || Kind.IsEmpty() || Source.IsEmpty() || !Time(Row,TEXT("t"),At) || At>Group.To ||
        (At<Group.From && Track!=TEXT("diagnostics")) ||
        (Row->HasField(TEXT("last")) && (!Time(Row,TEXT("last"),Last) || Last<At || Last>Group.To)) ||
        (Row->HasField(TEXT("count")) && (!Integer(Row,TEXT("count"),Count) || Count<1)) ||
        (Row->HasField(TEXT("key")) && (Track!=TEXT("keys") || !Row->HasTypedField<EJson::String>(TEXT("key")))) || Row->HasField(TEXT("track")) ||
        Group.Ids.Contains(Seq)) return false;
    if (Track==TEXT("markers") && Kind==TEXT("stop"))
    {
        Group.StopSeq=Seq;
        Group.StopTime=At;
    }
    Group.Press|=Group.Marker && Seq==Group.Marker && At==Group.Pressed && Track==TEXT("markers") && Kind==TEXT("save");
    Group.Ids.Add(Seq);
    Group.MaxSeq=FMath::Max(Group.MaxSeq,Seq);
    const FData* Detail=nullptr;
    if (Row->HasField(TEXT("data")) && !Row->TryGetObjectField(TEXT("data"),Detail)) return false;
    if (C.Policy)
    {
        const FString Level=Field(C.Policy,*Track);
        if ((Track==TEXT("adapters") && Level==TEXT("events") && (Kind==TEXT("snapshot") || Kind==TEXT("probe") ||
            (Kind==TEXT("fact") && Detail && (*Detail)->HasField(TEXT("pawn"))))) ||
            (Track==TEXT("aim") && Level==TEXT("edge") && Source==TEXT("follow")) ||
            (Track==TEXT("environment") && Level==TEXT("basic") && Detail &&
             Field(*Detail,TEXT("field"))==TEXT("overlaps"))) return false;
    }
    const FName Name(*Track);
    auto& Total=C.Totals.FindOrAdd(Name);
    if (Count>MAX_int32-Total) return false;
    Total+=int32(Count);
    if (Track==TEXT("adapters") && Detail && (*Detail)->HasField(TEXT("through_tick")))
    {
        if (C.Policy && Field(C.Policy,TEXT("adapters"))!=TEXT("samples")) return false;
        C.bDenseSamples=true;
    }
    if ((Track==TEXT("keys") || Track==TEXT("actions")) && (Source==TEXT("focus") || Source==TEXT("settings")) &&
        (Kind==TEXT("reset") || Kind==TEXT("resume"))) C.InterruptedInputs.Add(Name);
    if (Track==TEXT("motion") && Kind==TEXT("sample")) ++C.MotionSamples;
    const bool Button=Track==TEXT("keys"),Wheel=Key==TEXT("MouseScrollUp") || Key==TEXT("MouseScrollDown");
    if (Button && Kind==TEXT("axis") && (Key==TEXT("MouseX") || Key==TEXT("MouseY"))) ++C.Mouse;
    if (Button && Wheel && Kind==TEXT("down")) { if (Key==TEXT("MouseScrollUp")) ++C.WheelUp; else ++C.WheelDown; }
    if (C.Timeline.Num()<128 && (Track==TEXT("diagnostics") || Kind==TEXT("bookmark") ||
        Kind==TEXT("montage_start") || Kind==TEXT("destroy") || Kind==TEXT("spawn_aim") || Kind==TEXT("spawn_forward") ||
        (Button && Kind==TEXT("down") && !Wheel && Key!=TEXT("W") && Key!=TEXT("A") && Key!=TEXT("S") && Key!=TEXT("D"))))
    {
        auto Point=MakeShared<FJsonObject>();
        Point->SetStringField(TEXT("id"),FString::Printf(TEXT("e%lld"),Seq));
        Point->SetStringField(TEXT("track"),Track);
        Point->SetStringField(TEXT("event"),Kind);
        if (Button) Point->SetStringField(TEXT("key"),Key);
        Point->SetNumberField(TEXT("s"),InSeconds(At));
        Group.Points.Add(Seq,Point);
    }
    Note(Row,Detail,Track,Kind,Seq,At,Last,Tick,Group);
    return true;
}

static TSharedPtr<FJsonValue> Seconds(int64 Us)
{
    FString Text=FString::Printf(TEXT("%.6f"),Us/1e6);
    while (Text.EndsWith(TEXT("0"))) Text.LeftChopInline(1);
    Text.RemoveFromEnd(TEXT("."));
    return MakeShared<FJsonValueNumberString>(Text);
}

static bool Record(FArchive& Data,FGroup& G,FClip& C,int64 PreviousSeq,int64& Remaining,FString& Damage,
    FBytes* Output=nullptr,int64 Origin=0)
{
    Damage=TEXT("header");
    const int64 Offset=Data.Tell();
    if (Offset<0 || G.Limit-Offset<52) return false;
    uint8 Header[52];
    Data.Serialize(Header,52);
    if (Data.IsError() || FMemory::Memcmp(Header,"PWB1",4)) return false;
    auto Read=[&](auto& N,int32 Pos){ FMemory::Memcpy(&N,Header+Pos,sizeof(N)); };
    uint32 Stored,Raw,Crc,N;
    int64 From,To;
    Read(Stored,4); Read(Raw,8); Read(Crc,12); Read(From,32); Read(To,40); Read(N,48);
    if (!Stored || !Raw || Stored>MaxRecord || Raw>MaxRecord || Stored>G.Limit-Data.Tell() ||
        N>4096 || G.Ids.Num()+int64(N)>4096 || From!=G.From || To!=G.To) return false;
    if (Raw>Remaining) { Remaining=-1; return false; }
    Remaining-=Raw;
    FString Track;
    for (int32 I=16; I<32; ++I)
    {
        if (!Header[I]) continue;
        if (I!=16+Track.Len() || Header[I]>127) return false;
        Track.AppendChar(TCHAR(Header[I]));
    }
    if (!Allowed(C,Track) || G.Tracks.Contains(Track) || (!N && Track!=TEXT("keys") && Track!=TEXT("actions"))) return false;
    G.Tracks.Add(Track);
    G.Headers=FCrc::MemCrc32(Header,52,G.Headers);
    FBytes Body;
    Body.SetNumUninitialized(Stored);
    Data.Serialize(Body.GetData(),Stored);
    FData Payload;
    const FValues* Rows=nullptr;
    Damage=TEXT("checksum");
    if (Data.IsError() || FCrc::MemCrc32(Body.GetData(),Stored)!=Crc) return false;
    Damage=TEXT("compression");
    if (!Inflate(Body,Raw,Payload,Damage)) return false;
    Damage=TEXT("semantic");
    if (!Baseline(Payload,Track) || (!N && !Payload->HasField(TEXT("held")) && !Payload->HasField(TEXT("axes"))) || !Payload->TryGetArrayField(TEXT("rows"),Rows) || Rows->Num()!=int32(N)) return false;
    if (Track==TEXT("keys") || Track==TEXT("actions") || Track==TEXT("motion") || Track==TEXT("input"))
    {
        int64 Owner=0;
        Integer(Payload,TEXT("possession"),Owner);
        const FString Kind=Field(Payload,TEXT("body_kind"));
        if (G.Possession>=0 && (Owner!=G.Possession || Kind!=G.BodyKind)) return false;
        G.Possession=Owner;
        G.BodyKind=Kind;
    }
    // Segment replay already validated the original rows and their independent
    // baseline. Keep the payload clock. Project only the public index and facts.
    FValues Kept;
    if (Output)
    {
        for (const auto& Value:*Rows)
        {
            const auto& Row=Value->AsObject();
            int64 At=0,Start=0,End=0;
            if (!Time(Row,TEXT("t"),At)) return false;
            Start=End=At;
            if ((Row->HasField(TEXT("from")) && !Time(Row,TEXT("from"),Start)) ||
                (Row->HasField(TEXT("last")) && !Time(Row,TEXT("last"),End))) return false;
            if (Start>=Origin) { Kept.Add(Value); continue; }
            // Only delayed diagnostics and travel may precede a whole seal.
            if (Track!=TEXT("diagnostics") && Track!=TEXT("actors")) return false;
            if (End>=Origin)
            {
                const FName Name(*Track);
                ++C.Gaps.FindOrAdd(Name);
                C.LossWindows.FindOrAdd(Name).Include(TEXT("window_boundary"),0,0);
            }
        }
        if (Kept.Num()!=Rows->Num())
        {
            if (!Kept.Num()) return true;
            N=Kept.Num();
            Payload->SetArrayField(TEXT("rows"),Kept);
            Rows=&Kept;
            FBytes Rebuilt;
            if (!PackRecord(Payload,Track,From,To,N,Rebuilt,Stored,Raw,Crc)) return false;
            Output->Append(Rebuilt);
        }
        else
        {
            Output->Append(Header,52);
            Output->Append(Body);
        }
        if (Output->Num()>Storage::HistoryLimit) return false;
    }
    auto I=MakeShared<FJsonObject>();
    I->SetNumberField(TEXT("offset"),Output ? Output->Num()-52-Stored : Offset);
    I->SetNumberField(TEXT("stored"),Stored);
    I->SetNumberField(TEXT("size"),Raw);
    I->SetStringField(TEXT("crc"),FString::Printf(TEXT("%08x"),Crc));
    I->SetStringField(TEXT("track"),Track);
    I->SetField(TEXT("from"),Seconds(From-Origin));
    I->SetField(TEXT("to"),Seconds(To-Origin));
    I->SetNumberField(TEXT("n"),N);
    int64 First=0,Last=PreviousSeq,Travel=MAX_int64;
    TArray<FString> Names;
    for (const auto& Value:*Rows)
    {
        const FData* Row=nullptr;
        int64 Seq=0;
        if (!Value->TryGetObject(Row) || !Integer(*Row,TEXT("seq"),Seq) || Seq<=Last ||
            !InspectRow(*Row,Track,Seq,G,C)) return false;
        if (Output)
        {
            const FString Kind=Field(*Row,TEXT("event")).ToLower();
            if (Track!=TEXT("objects") && Kind!=TEXT("travel") && Kind!=TEXT("sample") && Kind!=TEXT("value"))
            {
                int64 Count=1;
                if ((*Row)->HasField(TEXT("count")) && !Integer(*Row,TEXT("count"),Count)) return false;
                G.Events.Emplace(Seq,FName(*Kind),int32(Count));
            }
        }
        if (!First) First=Seq;
        Last=Seq;
        if (Track==TEXT("actors") && Field(*Row,TEXT("event"))==TEXT("travel"))
        {
            int64 Start=0,At=0;
            if (!Time(*Row,TEXT("from"),Start) || !Time(*Row,TEXT("t"),At) || Start>At) return false;
            Travel=FMath::Min(Travel,Start);
        }
        else if ((*Row)->HasField(TEXT("from"))) return false;
        const FData* Detail=nullptr;
        if ((*Row)->TryGetObjectField(TEXT("data"),Detail))
            for (auto Key:{TEXT("object"),TEXT("owner")})
            {
                if (Names.Num()>32 || !(*Detail)->HasTypedField<EJson::String>(Key)) continue;
                FString Name=Field(*Detail,Key);
                if (!Names.ContainsByPredicate([&](const FString& Other){return Name.Equals(Other,ESearchCase::CaseSensitive);}))
                    Names.Add(MoveTemp(Name));
            }
    }
    if (Travel!=MAX_int64) I->SetField(TEXT("travel_from"),Seconds(Travel-Origin));
    if (Names.Num() && Names.Num()<=32)
    {
        FValues List;
        for (const auto& Name:Names) List.Add(MakeShared<FJsonValueString>(Name));
        I->SetArrayField(TEXT("objects"),List);
    }
    if (N) { I->SetNumberField(TEXT("first"),First); I->SetNumberField(TEXT("last"),Last); }
    auto& Entry=G.Index.AddDefaulted_GetRef();
    Entry.Track=FName(*Track);
    return IndexText(I,Entry.Json);
}

// Aggregate only the selected contiguous run. Ledger timestamps in the segment
// are generation-relative. Nothing from a preceding checkpoint is cumulative.
bool Assemble(const FData& Header,const TArray<FSegment>& Run,FReplay& Out,FBytes& Data,const std::atomic<bool>& Cancel)
{
    if (Run.IsEmpty()) return false;
    FClip C;
    if (!Bool(Header,TEXT("keys"),C.bKeys) || !Policy(Header,C)) return false;
    C.FixedKeys=true;
    Out.History=true;
    Out.Header=Header;
    const int64 Origin=Out.Origin=Run[0].From;
    FPast Past;
    int64 Previous=0,Remaining=512ll<<20,End=Origin;
    bool MissingOwner=false;
    for (const auto& Segment:Run)
    {
        if (Cancel || Segment.From!=End || !Segment.Facts) return false;
        End=Segment.To;
        const auto& Facts=Segment.Facts;
        const auto& Windows=Facts->GetObjectField(TEXT("loss_windows"));
        for (const auto& Pair:Facts->GetObjectField(TEXT("gaps"))->Values)
        {
            if (!Allowed(C,FString(Pair.Key))) return false;
            const FName Track(*Pair.Key);
            const auto& W=Windows->GetObjectField(Pair.Key);
            const FName Reason(*Field(W,TEXT("reason")));
            bool Bound=false;
            W->TryGetBoolField(TEXT("at_most"),Bound);
            auto Include=[&](double A,double B){
                int64 Left=FMath::RoundToInt64(A*1e6)-Origin,Right=FMath::RoundToInt64(B*1e6)-Origin;
                if (Right<0) { Bound=true; return false; }
                Bound|=Left<0;
                C.LossWindows.FindOrAdd(Track).Include(Reason,InSeconds(FMath::Max<int64>(0,Left)),InSeconds(Right));
                return true;
            };
            bool Any=false;
            const FValues* Ranges=nullptr;
            if (W->TryGetArrayField(TEXT("ranges"),Ranges))
            {
                for (const auto& Range:*Ranges)
                    Any|=Include(Range->AsArray()[0]->AsNumber(),Range->AsArray()[1]->AsNumber());
            }
            else Any=Include(W->GetNumberField(TEXT("first")),W->GetNumberField(TEXT("last")));
            if (!Any) continue;
            int32& Total=C.Gaps.FindOrAdd(Track);
            if (Pair.Value->AsNumber()>MAX_int32-Total-4096) return false;
            Total+=int32(Pair.Value->AsNumber());
            if (Bound) C.Bounded.Add(Track);
        }
        const FData* Conflicts=nullptr;
        if (Facts->TryGetObjectField(TEXT("action_name_conflicts"),Conflicts))
            for (const auto& Pair:(*Conflicts)->Values)
            {
                auto& Dest=Pair.Key==TEXT("actions") ? C.ActionsConflict : C.PeerConflict;
                const auto& Entry=Pair.Value->AsObject();
                for (const auto& Name:Entry->GetArrayField(TEXT("names"))) Dest.Observe(FName(*Name->AsString()),1);
                if (Entry->GetBoolField(TEXT("more"))) Dest.Overflow.First=1;
            }
        FMemoryReader Reader(Segment.Records);
        FGroup G;
        G.From=Segment.From;
        G.To=End;
        G.Limit=Segment.Records.Num();
        FString Damage;
        while (Reader.Tell()<G.Limit)
            if (Cancel || !Record(Reader,G,C,Previous,Remaining,Damage,&Data,Origin)) return false;
        Previous=FMath::Max(Previous,G.MaxSeq);
        MissingOwner|=G.Possession==0 && (G.Tracks.Contains(TEXT("motion")) || G.Tracks.Contains(TEXT("actions")));
        if (G.Possession>0)
        {
            if (!C.FirstPossession) C.FirstPossession=G.Possession;
            C.NeedsPawnSchema|=C.FirstPossession!=G.Possession;
        }
        C.NeedsPawnSchema|=Facts->HasField(TEXT("pawns"));
        if (MissingOwner && C.NeedsPawnSchema) return false;
        G.Events.Sort([](const auto& A,const auto& B){return A.template Get<0>()<B.template Get<0>();});
        for (const auto& Event:G.Events)
            if (C.Highlights.Num()<32) C.Highlights.FindOrAdd(Event.Get<1>())+=Event.Get<2>();
        G.Points.KeySort([](int64 A,int64 B){return A<B;});
        for (const auto& Pair:G.Points)
        {
            if (C.Timeline.Num()==128) break;
            int64 At=0;
            if (!Time(Pair.Value,TEXT("s"),At) || At<Origin) return false;
            Out.ExactPoints.Add(Seconds(At-Origin));
            C.Timeline.Add(MakeShared<FJsonValueObject>(Pair.Value));
        }
        for (auto& N:G.Notes) { N.At-=Origin; N.Last-=Origin; }
        Out.State=Producer(C,InSeconds(End-Origin));
        Merge(G,Out.State,Out.Index.Num(),Past,Out.Evidence);
        Out.Index.Append(MoveTemp(G.Index));
        Out.Ends.Add(End-Origin);
        if (Out.Ends.Num()>5) Out.Ends.RemoveAt(0);
        ++Out.Seals;
    }
    Out.Bytes=Data.Num();
    Observed(C,Out.State);
    if (C.Policy) Out.State->SetObjectField(TEXT("capture_policy"),C.Policy);
    if (C.NeedsPawnSchema) Out.State->SetBoolField(TEXT("pawns"),true);
    Out.State->SetBoolField(TEXT("viewport_keys"),C.bKeys);
    Out.State->SetNumberField(TEXT("data_bytes"),Out.Bytes);
    Out.State->SetNumberField(TEXT("duration"),InSeconds(End-Origin));
    return true;
}

static bool PointsValid(const FData& Seal,FGroup& G,FClip& C)
{
    const FValues* Points=nullptr;
    if (!Seal->TryGetArrayField(TEXT("points"),Points) ||
        Points->Num()!=FMath::Min(128-C.Timeline.Num(),G.Points.Num())) return false;
    G.Points.KeySort([](int64 A,int64 B){return A<B;});
    int32 I=0;
    for (const auto& Pair:G.Points)
    {
        if (I==Points->Num()) break;
        const FValues* Point=nullptr;
        if (!(*Points)[I++]->TryGetArray(Point) || Point->Num()!=2 ||
            (*Point)[0]->Type!=EJson::String || (*Point)[0]->AsString()!=Field(Pair.Value,TEXT("id")) ||
            (*Point)[1]->Type!=EJson::Number) return false;
        const double S=(*Point)[1]->AsNumber();
        if (S<0 || FMath::Abs(S-Pair.Value->GetNumberField(TEXT("s")))>.000501 ||
            FMath::Abs(S*1000-FMath::RoundToDouble(S*1000))>1.e-5) return false;
        G.Exact.Add(Pair.Value->GetNumberField(TEXT("s")));
        Pair.Value->SetNumberField(TEXT("s"),S);
        C.Timeline.Add(MakeShared<FJsonValueObject>(Pair.Value));
    }
    return true;
}

FReplay Replay(FArchive& Stream,FArchive& Data,const FString& Id,const FString& Project)
{
    FReplay Out;
    FClip C; // Scratch only. No reference to an incomplete group's counters escapes.
    const int64 Size=Stream.TotalSize(),Extent=Data.TotalSize();
    // From a save's header: its press and marker, and the last moment its checkpoints may reach.
    int64 Pressed=0,Marker=0,End=0;
    bool Anchored=false;
    auto Stop=[&](EResult Result){
        Out.Result=Stream.IsError() || Data.IsError() ? EResult::IO : Result;
        if (Out.Result==EResult::Damaged || Out.Result==EResult::BadJournal) Out.RejectedSeal=Out.Seals+1;
        if (Out.Save)
            Out.Press=!Marker ? EPress::PostPlay : Anchored ? EPress::Verified :
                Out.Ends.IsEmpty() || Out.Ends.Last()<Pressed ? EPress::BeforePress : EPress::Unverified;
        return MoveTemp(Out);
    };
    if (Size<0 || Extent<0 || Stream.Tell()!=0 || Data.Tell()!=0) return Stop(EResult::IO);
    if (Size<int64(sizeof(Storage::Prefix))) return Stop(EResult::Torn);
    Storage::Prefix Prologue;
    Stream.Serialize(&Prologue,sizeof(Prologue));
    // The mutable quota slot is never evidence for or against a checkpoint.
    if (Prologue.Magic!=Storage::Prefix{}.Magic || (Prologue.Kind!=1 && Prologue.Kind!=3)) return Stop(EResult::Unsupported);
    FGuid Generation;
    FMemory::Memcpy(&Generation,Prologue.Generation,16);
    // The store holds 2 GiB. Charge decoded work separately, one bounded DOM at a time.
    constexpr int64 StoreLimit=2ll<<30;
    if (Extent>StoreLimit) return Stop(EResult::Limit);
    int64 Remaining=StoreLimit*16;
    int64 Previous=0;
    bool MissingOwner=false;
    FPast Past;
    for (uint32 Ordinal=0; Stream.Tell()<Size; ++Ordinal)
    {
        FEnvelope H;
        const int64 Left=Size-Stream.Tell();
        if (Left<int64(sizeof(H))) return Stop(EResult::Torn);
        Stream.Serialize(&H,sizeof(H));
        if (Stream.IsError()) return Stop(EResult::IO);
        if (H.Magic!=FEnvelope{}.Magic) return Stop(EResult::BadJournal);
        if (H.Version!=1) return Stop(EResult::Unsupported);
        if (!H.Length || H.Length>MaxFrame || Stream.Tell()+H.Length>MaxJournal) return Stop(EResult::BadJournal);
        if (Size-Stream.Tell()<H.Length) return Stop(EResult::Torn);
        FBytes Body;
        Body.SetNumUninitialized(H.Length);
        Stream.Serialize(Body.GetData(),Body.Num());
        FData Frame;
        if (Stream.IsError() || Check(H,Body.GetData())!=H.Crc || H.Sequence!=Ordinal ||
            !H.Generation.IsValid() || !Decode(Body,Frame)) return Stop(EResult::BadJournal);
        if (!Ordinal)
        {
            if (H.Kind!=1) return Stop(EResult::BadJournal);
            if (Id.Len()!=16 || !Algo::AllOf(Id,[](TCHAR Ch){return FChar::IsHexDigit(Ch);}) || Project.IsEmpty() || Field(Frame,TEXT("id"))!=Id ||
                Field(Frame,TEXT("identity"))!=Project) return Stop(EResult::Foreign);
            double StartClock=0;
            const FString Mode=Field(Frame,TEXT("mode"));
            const FString Detail=Field(Frame,TEXT("capture_detail"));
            const bool Manual=Mode==TEXT("Manual");
            if (!Manual && Mode!=Detail) return Stop(EResult::BadJournal);
            Out.History=Prologue.Kind==3;
            C.FixedKeys=Out.History;
            int64 Version=0;
            if (Out.History && (Manual || !Integer(Frame,TEXT("history_version"),Version) || Version!=1)) return Stop(EResult::BadJournal);
            if (Frame->HasField(TEXT("save"))==(Manual || Out.History)) return Stop(EResult::BadJournal);
            if (!Bool(Frame,TEXT("keys"),C.bKeys) ||
                !Bool(Frame,TEXT("every_tick_requested"),C.bEveryTickRequested) ||
                !Number(Frame,TEXT("start"),StartClock) || !Policy(Frame,C)) return Stop(EResult::BadJournal);
            for (auto Key:{TEXT("project"),TEXT("world"),TEXT("map"),TEXT("engine"),TEXT("plugin"),
                TEXT("build"),TEXT("revision"),TEXT("captured_utc")})
                if (!Frame->HasTypedField<EJson::String>(Key)) return Stop(EResult::BadJournal);
            if (Generation!=H.Generation) return Stop(EResult::Foreign);
            if (!Manual && !Out.History)
            {
                const FData* Save=nullptr;
                int64 History=0,Tail=0;
                bool AfterPlay=false;
                if (!Frame->TryGetObjectField(TEXT("save"),Save) || (*Save)->Values.Num()!=5 ||
                    !Integer(*Save,TEXT("pressed"),Pressed) || !Integer(*Save,TEXT("history"),History) ||
                    !Integer(*Save,TEXT("tail"),Tail) || (Tail!=0 && Tail!=3) || !Bool(*Save,TEXT("after_play"),AfterPlay) ||
                    !Integer(*Save,TEXT("marker"),Marker) || AfterPlay==(Marker!=0)) return Stop(EResult::BadJournal);
                End=Pressed+Tail*1000000;
                Out.Save=*Save;
            }
            Out.Header=Frame;
            continue;
        }
        if (H.Generation!=Generation) return Stop(EResult::Foreign);
        if (H.Kind==3)
        {
            int64 Last=0,Bytes=0,Length=0;
            const FString Crc=Field(Frame,TEXT("crc")),Reason=Field(Frame,TEXT("reason"));
            if (!Out.Seals || Stream.Tell()!=Size || !Integer(Frame,TEXT("last"),Last) || Last!=Out.Seals ||
                !Integer(Frame,TEXT("bytes"),Bytes) || Bytes!=Out.Bytes || !Bytes || Bytes!=Extent ||
                !Integer(Frame,TEXT("length"),Length) || Length<1 || Length>MaxRecord || Crc.Len()!=8 ||
                !Frame->HasTypedField<EJson::String>(TEXT("reason")) ||
                (!Reason.IsEmpty() && Reason!=TEXT("store_full") && Reason!=TEXT("index_limit") &&
                 Reason!=TEXT("memory") && Reason!=TEXT("write_failed"))) return Stop(EResult::BadJournal);
            for (TCHAR Ch:Crc) if (!FChar::IsHexDigit(Ch)) return Stop(EResult::BadJournal);
            Out.Final=Frame; // Candidate only. Publication requires matching the actual manifest.
            return Stop(EResult::Final);
        }
        if (H.Kind!=2) return Stop(EResult::Unsupported);
        FGroup G;
        int64 Before=0,Count=0,Headers=0;
        const FData* Facts=nullptr;
        bool Pawns=false,Press=false;
        if (!Integer(Frame,TEXT("from"),G.From) || !Integer(Frame,TEXT("to"),G.To) || G.To<G.From ||
            (Out.Seals && G.From<Out.Ends.Last()) || !Integer(Frame,TEXT("before"),Before) || Before!=Out.Bytes ||
            !Integer(Frame,TEXT("bytes"),G.Limit) || G.Limit<Before || !Integer(Frame,TEXT("records"),Count) ||
            Count>19 || Out.Index.Num()+Count>12000 || !Integer(Frame,TEXT("headers"),Headers) || Headers>MAX_uint32 ||
            !Bool(Frame,TEXT("pawns"),Pawns) || (!Pawns && (C.Policy || C.NeedsPawnSchema)) ||
            !Frame->TryGetObjectField(TEXT("facts"),Facts) || !FactsValid(*Facts,C,G.To,Out.State) ||
            (Out.Save && G.To>End) ||
            (Frame->HasField(TEXT("press")) && (!Bool(Frame,TEXT("press"),Press) || !Press || !Marker || Anchored)))
            return Stop(EResult::BadJournal);
        if (!Out.Seals) Out.First=G.From;
        G.Marker=Marker;
        G.Pressed=Pressed;
        Out.Damage=TEXT("length");
        if (G.Limit>Extent) return Stop(EResult::Damaged);
        for (int32 I=0; I<Count; ++I)
            if (!Record(Data,G,C,Previous,Remaining,Out.Damage)) return Stop(Remaining<0 ? EResult::Limit : EResult::Damaged);
        Out.Damage=TEXT("header");
        if (Data.Tell()!=G.Limit || G.Headers!=Headers) return Stop(EResult::Damaged);
        MissingOwner|=G.Possession==0 && (G.Tracks.Contains(TEXT("motion")) || G.Tracks.Contains(TEXT("actions")));
        if (Pawns && MissingOwner) return Stop(EResult::Damaged);
        // The flag alone proves nothing. Its row must be among the records just read.
        if ((Press && !G.Press) || !PointsValid(Frame,G,C)) return Stop(EResult::BadJournal);
        for (double T:G.Exact) Out.ExactPoints.Add(MakeShared<FJsonValueNumber>(T));
        if (G.StopSeq) { Out.StopSeq=G.StopSeq; Out.StopTime=G.StopTime; }
        Anchored|=Press;
        Previous=FMath::Max(Previous,G.MaxSeq);
        C.NeedsPawnSchema=Pawns;
        if (!Out.History) C.bKeys|=G.Tracks.Contains(TEXT("keys")) || (*Facts)->GetObjectField(TEXT("gaps"))->HasField(TEXT("keys"));
        Out.State=*Facts;
        Observed(C,Out.State);
        if (C.Policy)
        {
            auto Effective=MakeShared<FJsonObject>();
            Effective->Values=C.Policy->Values;
            if (C.bKeys) Effective->SetStringField(TEXT("keys"),TEXT("on"));
            Out.State->SetObjectField(TEXT("capture_policy"),Effective);
        }
        if (Pawns) Out.State->SetBoolField(TEXT("pawns"),true);
        Out.State->SetBoolField(TEXT("viewport_keys"),C.bKeys);
        Out.State->SetNumberField(TEXT("data_bytes"),G.Limit);
        Out.State->SetNumberField(TEXT("duration"),InSeconds(G.To));
        Merge(G,Out.State,Out.Index.Num(),Past,Out.Evidence);
        Out.Index.Append(MoveTemp(G.Index));
        Out.Bytes=G.Limit;
        Out.Ends.Add(G.To);
        if (Out.Ends.Num()>5) Out.Ends.RemoveAt(0);
        ++Out.Seals;
    }
    if (!Out.Header) return Stop(EResult::Torn);
    return Stop(Extent==Out.Bytes ? EResult::Prefix : EResult::Uncommitted);
}

// The first frame alone, checked as a replay checks it.
template<class FRead>
static Storage::Result Opening(const Storage::Prefix& Prefix,FRead&& Read,const FString& Id,const FString& Project,
    FData* Out=nullptr)
{
    using Storage::Result;
    FEnvelope H;
    auto Status=Read(sizeof(Prefix),&H,sizeof(H));
    if (Status!=Result::Ok) return Status;
    if (!H.Length || H.Length>MaxFrame) return Result::Identity;
    FBytes Header,Empty;
    Header.Append(reinterpret_cast<const uint8*>(&Prefix),sizeof(Prefix));
    Header.Append(reinterpret_cast<const uint8*>(&H),sizeof(H));
    const int32 Offset=Header.AddUninitialized(H.Length);
    Status=Read(Offset,Header.GetData()+Offset,H.Length);
    if (Status!=Result::Ok) return Status;
    FMemoryReader Stream(Header),Data(Empty);
    const auto Replayed=Replay(Stream,Data,Id,Project);
    if (Replayed.Result!=EResult::Prefix) return Result::Identity;
    if (Out) *Out=Replayed.Header;
    return Result::Ok;
}

Storage::Result Claim(Storage::Reservation& Space,const Storage::Candidate& Expected,
    const FGuid& Generation,const FString& Id,const FString& Project)
{
    if (Space.Folder!=Space.Root+L"\\"+*Id) return Storage::Result::Identity;
    return Space.Claim(Expected,&Generation,[&](const Storage::Prefix& Prefix,auto Read){
        return Opening(Prefix,Read,Id,Project);
    });
}

Storage::Result Peek(const FString& Root,const FString& Id,const FString& Project,FGuid& Generation,FData& Header)
{
    using Storage::Result;
    const FString Folder=Root/Id, File=Folder/TEXT("journal.bin");
    Storage::Guard Lock(*Root);
    if (!Lock.Locked) return Result::Busy;
    if (!Storage::Plain(*Folder) || !Storage::Plain(*File)) return Result::Identity;
    return Storage::Look(*File,[&](auto Read){
        Storage::Prefix Prefix;
        const auto Status=Read(0,&Prefix,sizeof(Prefix));
        if (Status!=Result::Ok) return Status;
        if (Prefix.Magic!=Storage::Prefix{}.Magic || (Prefix.Kind!=1 && Prefix.Kind!=3)) return Result::Identity;
        FMemory::Memcpy(&Generation,Prefix.Generation,16);
        return Opening(Prefix,Read,Id,Project,&Header);
    });
}

#if PW_TEST_HOST
#include "JournalTrial.inl"
#endif
}
