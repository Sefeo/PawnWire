// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "WireRecovery.h"
#include "WireHistory.h"
#include "Serialization/MemoryReader.h"
#include "WireJson.h"
#include "Algo/AllOf.h"
#include "Serialization/JsonSerializer.h"
#include "Async/Async.h"
#include "Misc/ScopeLock.h"

namespace PawnWire::Recovery
{
using Storage::Result;
using Journal::FBytes;
using Journal::FReplay;
using Journal::EResult;
using Journal::EPress;
constexpr int32 MaxManifest=8*1024*1024;
static constexpr auto Part=TEXT("blocks.bin.part");
static constexpr auto DataName=TEXT("blocks.bin");
static constexpr auto Manifest=TEXT("manifest.json");
static constexpr auto WriterStage=TEXT("manifest.json.part");

static FString Native(FString Name)
{
    Name=FPaths::ConvertRelativePathToFull(Name);
    FPaths::MakePlatformFilename(Name);
    return Name;
}

static bool Stamp(const FString& Value)
{
    FDateTime T;
    return FDateTime::ParseIso8601(*Value,T) && T.ToIso8601()==Value;
}

static FString Stem(const FRequest& Q)
{
    return TEXT("recover-")+Q.Generation.ToString(EGuidFormats::Digits).ToLower();
}

// The stamp lives in the name so even a torn JSON stage has one deterministic spelling.
static bool HistorySlot(const FRequest& Q,const FString& Name)
{
    if (!Q.History) return false;
    for (int32 I=0; I<=Recent::Slots; ++I)
        if (Recent::FDisk::Leaf(Q.Generation,I).Equals(Name,ESearchCase::CaseSensitive)) return true;
    return false;
}

static bool Names(const FRequest& Q,FString& Stage,FString& Utc)
{
    const FString Prefix=Stem(Q)+TEXT("-");
    for (const auto& Pair:Q.Files)
    {
        const FString& N=Pair.Key;
        if (HistorySlot(Q,N)) continue;
        if (N==TEXT("journal.bin") || N==Part || N==DataName || N==Manifest ||
            N==WriterStage || N==Stem(Q)+TEXT(".bin")) continue;
        if (!Stage.IsEmpty() || !N.StartsWith(Prefix,ESearchCase::CaseSensitive) ||
            !N.EndsWith(TEXT(".json"),ESearchCase::CaseSensitive)) return false;
        const FString Digits=N.Mid(Prefix.Len(),N.Len()-Prefix.Len()-5);
        int64 Ticks=0;
        if (!LexTryParseString(Ticks,*Digits) || Ticks<=0 || Ticks>FDateTime::MaxValue().GetTicks() ||
            FString::Printf(TEXT("%lld"),Ticks)!=Digits) return false;
        Stage=N;
        Utc=FDateTime(Ticks).ToIso8601();
    }
    return true;
}

Result Snapshot(FRequest& Q)
{
    if (Q.Id.Len()!=16 || !Algo::AllOf(Q.Id,[](TCHAR Ch){return FChar::IsHexDigit(Ch);}) ||
        !Q.Generation.IsValid() || Q.Project.IsEmpty()) return Result::Identity;
    Q.Root=Native(Q.Root);
    const Storage::Path Dir=*Native(Q.Root/Q.Id);
    if (!Storage::Plain(*Q.Root) || !Storage::Plain(*Native(FPaths::GetPath(Q.Root))) ||
        !Storage::Plain(Dir.c_str())) return Result::Identity;
    Q.Files.Reset();
    auto Status=Storage::List(Dir,Q.Files,Q.History);
    if (Status!=Result::Ok) return Status;
    FString Stage,Utc;
    if (!Q.Files.Contains(TEXT("journal.bin")) || !Names(Q,Stage,Utc)) return Result::Identity;
    return Q.Candidate.Inspect(Dir,Q.Files.Contains(Part) ? Storage::Blocks::Part :
        Q.Files.Contains(DataName) ? Storage::Blocks::Final : Storage::Blocks::None);
}

// Serial reads use the same pinned files as validation. Cancellation is checked
// on each envelope, record header and compressed body.
class FInput final : public FArchive
{
    const Storage::Reservation& Owner;
    const FStage* Source;
    const std::atomic<bool>& Cancel;
    int64 Offset=0,Size;
public:
    FInput(const Storage::Reservation& In,const FStage* File,const std::atomic<bool>& Stop)
        :Owner(In),Source(File),Cancel(Stop),Size(File ? (File->Open() ? File->Length() : 0) : Storage::JournalSize(In))
    { SetIsLoading(true); }
    int64 Tell() override { return Offset; }
    int64 TotalSize() override { return Size; }
    void Serialize(void* Buffer,int64 Count) override
    {
        if (IsError() || Cancel || Count<0 || Count>MAX_int32 || Count>Size-Offset ||
            !(Source ? Source->Read(Offset,Buffer,int32(Count)) : Owner.Read(Offset,Buffer,uint32(Count))==Result::Ok))
        {
            SetError();
            return;
        }
        Offset+=Count;
    }
};

static FData Facts(const FReplay& R)
{
    auto M=MakeShared<FJsonObject>();
    auto Copy=[&](const FData& Source,const TCHAR* Key){
        if (auto Value=Source->TryGetField(Key)) M->SetField(Key,Value);
    };
    for (auto Key:{TEXT("network"),TEXT("every_tick_requested"),TEXT("plugin"),TEXT("engine"),TEXT("build"),
        TEXT("revision"),TEXT("project"),TEXT("map"),TEXT("world"),TEXT("mode"),TEXT("capture_detail"),TEXT("id")})
        Copy(R.Header,Key);
    for (auto Key:{TEXT("action_name_conflicts"),TEXT("drops"),TEXT("gaps"),TEXT("loss_windows"),TEXT("events"),
        TEXT("motion_samples"),TEXT("input_transitions"),TEXT("every_tick_samples"),TEXT("mouse_axes"),TEXT("wheel_up"),
        TEXT("wheel_down"),TEXT("highlights"),TEXT("counts"),TEXT("capture_policy"),TEXT("pawns"),TEXT("viewport_keys"),
        TEXT("data_bytes"),TEXT("duration")}) Copy(R.State,Key);
    M->SetNumberField(TEXT("bytes"),R.Bytes);
    M->SetStringField(TEXT("live_coding"),TEXT("unknown"));
    M->SetStringField(TEXT("source_dirty"),TEXT("unknown"));
    M->SetStringField(TEXT("presentation"),TEXT("nearby_world_and_tracked"));
    return M;
}

static bool Original(const FReplay& R,const FBytes& Raw,bool Published)
{
    FData M;
    if (!R.State || (!Published && !R.Final)) return false;
    if (R.Final && (R.Final->GetNumberField(TEXT("length"))!=Raw.Num() ||
        Field(R.Final,TEXT("crc"))!=FString::Printf(TEXT("%08x"),FCrc::MemCrc32(Raw.GetData(),Raw.Num())))) return false;
    if (!Journal::Decode(Raw,M) || !Stamp(Field(M,TEXT("saved_utc")))) return false;
    const FString Reason=R.Final ? Field(R.Final,TEXT("reason")) : Field(M,TEXT("ended_early"));
    if (!Reason.IsEmpty() && Reason!=TEXT("memory") && Reason!=TEXT("index_limit") &&
        Reason!=TEXT("write_failed") && Reason!=TEXT("store_full")) return false;
    if (Field(M,TEXT("ended_early"))!=Reason || M->HasField(TEXT("ended_early"))==Reason.IsEmpty()) return false;
    const FValues* Index=nullptr;
    if (!M->TryGetArrayField(TEXT("blocks"),Index) || Index->Num()!=R.Index.Num()) return false;
    for (int32 I=0; I<Index->Num(); ++I)
    {
        FData Item;
        const FUtf8String& Entry=R.Index[I].Json;
        if (!Journal::Decode(FBytes(reinterpret_cast<const uint8*>(*Entry),Entry.Len()),Item) ||
            !FJsonValue::CompareEqual(FJsonValueObject(Item),*(*Index)[I])) return false;
    }
    auto Number=[&](const TCHAR* Key){
        double X=0;
        return M->HasTypedField<EJson::Number>(Key) && M->TryGetNumberField(Key,X) ? X : -1.;
    };
    const double Duration=Number(TEXT("duration")),Save=Number(TEXT("save")),Marker=Number(TEXT("marker_seq"));
    const double Tail=Number(TEXT("tail_requested")),Actual=Number(TEXT("tail_actual"));
    if (Number(TEXT("schema"))!=4 || Number(TEXT("sample_p95_us"))<0 || Number(TEXT("sample_peak_us"))<0 ||
        Duration<Journal::InSeconds(R.Ends.Last()) || Duration>Storage::StoreLimit || Save<0 || Save>Duration || Marker<0 ||
        Marker>9007199254740991. || Marker!=FMath::FloorToDouble(Marker) || Tail<0 || Actual<0 || Actual>Tail ||
        M->HasField(TEXT("recovery")) || M->HasField(TEXT("recovered_utc"))) return false;
    if (R.Save)
    {
        const double History=R.Save->GetNumberField(TEXT("history"));
        if (!Reason.IsEmpty() || (R.Press!=EPress::Verified && R.Press!=EPress::PostPlay) ||
            Marker!=R.Save->GetNumberField(TEXT("marker")) || Tail!=R.Save->GetNumberField(TEXT("tail")) ||
            FMath::Abs(Save*1e6-R.Save->GetNumberField(TEXT("pressed")))>.001 ||
            FMath::Abs(Duration-Save-Actual)>.0000011 || Duration>Save+Tail+.000001 ||
            (History && (History!=Number(TEXT("requested_history_s")) ||
             !M->HasTypedField<EJson::String>(TEXT("history_reason"))))) return false;
    }
    else
    {
        if (Tail || Actual) return false;
        if (Marker)
        {
            if (!Reason.IsEmpty() || Marker!=R.StopSeq || Save*1e6>R.StopTime+.001 ||
                R.StopTime>Duration*1e6+.001) return false;
        }
        else if (Save!=Duration)
        {
            const FData* Loss=nullptr;
            if (!Reason.IsEmpty() || !R.State->GetObjectField(TEXT("loss_windows"))->TryGetObjectField(TEXT("markers"),Loss) ||
                (*Loss)->GetNumberField(TEXT("last"))<Save || (*Loss)->GetNumberField(TEXT("first"))>Duration) return false;
        }
    }
    auto Expected=Facts(R);
    Expected->RemoveField(TEXT("duration"));
    if (!Reason.IsEmpty() && !Expected->GetObjectField(TEXT("loss_windows"))->HasField(TEXT("markers")))
    {
        const FData *Windows=nullptr,*Limit=nullptr;
        double First=0,Last=0;
        if (!M->TryGetObjectField(TEXT("loss_windows"),Windows) || !(*Windows)->TryGetObjectField(TEXT("markers"),Limit) ||
            Field(*Limit,TEXT("reason"))!=TEXT("recording_limit") || (*Limit)->Values.Num()!=3 ||
            !(*Limit)->TryGetNumberField(TEXT("first"),First) || !(*Limit)->TryGetNumberField(TEXT("last"),Last) ||
            First!=Duration || Last!=Duration) return false;
        (*Windows)->RemoveField(TEXT("markers"));
    }
    for (const auto& Pair:Expected->Values)
    {
        const auto Other=M->TryGetField(Pair.Key);
        if (!Other || !FJsonValue::CompareEqual(*Pair.Value,*Other)) return false;
    }
    for (auto Key:{TEXT("schema"),TEXT("duration"),TEXT("saved_utc"),TEXT("save"),TEXT("marker_seq"),TEXT("tail_requested"),
        TEXT("tail_actual"),TEXT("sample_p95_us"),TEXT("sample_peak_us"),TEXT("ended_early"),TEXT("blocks")}) M->RemoveField(Key);
    if (R.Save && R.Save->GetNumberField(TEXT("history")))
    {
        M->RemoveField(TEXT("requested_history_s"));
        M->RemoveField(TEXT("history_reason"));
    }
    return M->Values.Num()==Expected->Values.Num();
}

static bool Recovered(const FReplay& R,const FString& Utc,FBytes& Raw,const FData& Published={})
{
    auto M=Facts(R);
    M->SetNumberField(TEXT("schema"),5);
    M->SetStringField(TEXT("captured_utc"),Field(R.Header,TEXT("captured_utc")));
    M->SetStringField(TEXT("recovered_utc"),Utc);
    M->SetStringField(TEXT("ended_early"),TEXT("interrupted"));
    for (auto Key:{TEXT("sample_p95_us"),TEXT("sample_peak_us"),TEXT("save")})
        M->SetField(Key,MakeShared<FJsonValueNull>());
    FValues Points;
    for (const auto& Item:R.State->GetArrayField(TEXT("highlights")))
    {
        auto P=MakeShared<FJsonObject>();
        P->Values=Item->AsObject()->Values;
        P->SetField(TEXT("s"),R.ExactPoints[Points.Num()]);
        Points.Add(MakeShared<FJsonValueObject>(P));
    }
    M->SetArrayField(TEXT("highlights"),Points);
    auto Proof=MakeShared<FJsonObject>();
    M->SetObjectField(TEXT("recovery"),Proof);
    Proof->SetStringField(TEXT("source"),R.History ? TEXT("history") : R.Save ? TEXT("f9") : TEXT("manual"));
    Proof->SetNumberField(TEXT("retained_from_s"),Journal::InSeconds(R.Origin));
    if (R.History && R.MissingStart) Proof->SetBoolField(TEXT("missing_start"),true);
    Proof->SetNumberField(TEXT("verified_through_s"),Journal::InSeconds(R.Ends.Last()));
    Proof->SetBoolField(TEXT("missing_end"),true);
    Proof->SetField(TEXT("missing_duration_s"),MakeShared<FJsonValueNull>());
    Proof->SetStringField(TEXT("termination"),TEXT("unknown"));
    Proof->SetObjectField(TEXT("evidence"),R.Evidence.Json(R.State));
    if (R.Save)
    {
        Proof->SetStringField(TEXT("press"),R.Press==EPress::Verified ? TEXT("verified") :
            R.Press==EPress::BeforePress ? TEXT("before_press") :
            R.Press==EPress::PostPlay ? TEXT("post_play") : TEXT("unverified"));
        if (R.Press==EPress::Verified)
        {
            const double Press=R.Save->GetNumberField(TEXT("pressed"));
            M->SetNumberField(TEXT("save"),Journal::InSeconds(int64(Press)));
            M->SetNumberField(TEXT("marker_seq"),R.Save->GetNumberField(TEXT("marker")));
            M->SetNumberField(TEXT("tail_requested"),R.Save->GetNumberField(TEXT("tail")));
            M->SetNumberField(TEXT("tail_actual"),Journal::InSeconds(R.Ends.Last()-int64(Press)));
        }
    }
    else
    {
        FValues Ends;
        for (auto End:R.Ends) Ends.Add(MakeShared<FJsonValueNumber>(End));
        Proof->SetArrayField(TEXT("checkpoint_ends_us"),Ends);
    }
    FValues Rejected;
    auto Reject=[&](const TCHAR* State,const FString& Why){
        auto Region=MakeShared<FJsonObject>();
        Region->SetStringField(TEXT("state"),State);
        Region->SetStringField(TEXT("reason"),Why);
        Rejected.Add(MakeShared<FJsonValueObject>(Region));
    };
    if (R.Result==EResult::Damaged) Reject(TEXT("damaged"),R.Damage);
    else if (R.Result==EResult::BadJournal) Reject(TEXT("uncommitted"),TEXT("no_checkpoint"));
    else if (R.Result==EResult::Torn || R.Result==EResult::Uncommitted)
        Reject(TEXT("uncommitted"),R.Result==EResult::Torn ? TEXT("torn_checkpoint") : TEXT("no_checkpoint"));
    // After cleanup the discarded suffix is no longer available as evidence.
    if (Published)
    {
        const FData* Info=nullptr;
        const FValues* Saved=nullptr;
        if (!Published->TryGetObjectField(TEXT("recovery"),Info) || !(*Info)->TryGetArrayField(TEXT("rejected"),Saved) ||
            Saved->Num()>1) return false;
        if (Saved->Num())
        {
            const FData* Item=nullptr;
            if (!(*Saved)[0]->TryGetObject(Item) || (*Item)->Values.Num()!=2) return false;
            const FString State=Field(*Item,TEXT("state")),Why=Field(*Item,TEXT("reason"));
            if (!(State==TEXT("damaged") && (Why==TEXT("length") || Why==TEXT("semantic") || Why==TEXT("header") ||
                Why==TEXT("schema") || Why==TEXT("compression") || Why==TEXT("checksum"))) &&
                !(State==TEXT("uncommitted") && (Why==TEXT("no_checkpoint") || Why==TEXT("torn_checkpoint")))) return false;
            Rejected=*Saved;
        }
    }
    Proof->SetArrayField(TEXT("rejected"),Rejected);
    FString Text;
    auto Writer=TJsonWriterFactory<TCHAR,TCondensedJsonPrintPolicy<TCHAR>>::Create(&Text);
    Writer->WriteObjectStart();
    for (const auto& Pair:M->Values)
        if (!FJsonSerializer::Serialize(Pair.Value,FString(*Pair.Key),Writer,false)) return false;
    Writer->WriteArrayStart(TEXT("blocks"));
    for (const auto& Entry:R.Index) Writer->WriteRawJSONValue(FUtf8StringView(Entry.Json));
    Writer->WriteArrayEnd();
    Writer->WriteObjectEnd();
    if (!Writer->Close()) return false;
    FTCHARToUTF8 Bytes(*Text);
    if (Bytes.Length()>MaxManifest) return false;
    Raw.Append(reinterpret_cast<const uint8*>(Bytes.Get()),Bytes.Length());
    return true;
}

static bool Load(const FStage& File,FBytes& Raw)
{
    const int64 Size=File.Length();
    if (Size<0 || Size>MaxManifest) return false;
    Raw.SetNumUninitialized(int32(Size));
    return File.Read(0,Raw.GetData(),Raw.Num());
}

static bool Match(const FStage& Source,const FStage& Other,int64 Size,const std::atomic<bool>& Cancel)
{
    if (!Other.Matches(Size)) return false;
    uint8 A[16384],B[16384];
    for (int64 At=0; At<Size; At+=sizeof(A))
    {
        const int32 N=int32(FMath::Min<int64>(sizeof(A),Size-At));
        if (Cancel || !Source.Read(At,A,N) || !Other.Read(At,B,N) || FMemory::Memcmp(A,B,N)) return false;
    }
    return true;
}

static Result Run(const FRequest& Q,const std::atomic<bool>& Cancel,FOutcome& Out,FRequest* Retry=nullptr)
{
    if (Cancel) return Result::Busy;
    if (Q.Project!=Journal::ProjectIdentity()) return Result::Identity;
    FRequest Now=Q;
    Result Status=Snapshot(Now);
    if (Status!=Result::Ok) return Status;
    if (Now.History!=Q.History || Now.Root!=Q.Root || !Q.Files.OrderIndependentCompareEqual(Now.Files) ||
        Now.Candidate.DataName!=Q.Candidate.DataName || Now.Candidate.Parent!=Q.Candidate.Parent) return Result::Identity;
    const FString Dir=Native(Q.Root/Q.Id);
    auto Name=[&](const FString& Leaf){ return Native(Dir/Leaf); };
    Storage::Reservation Owner;
    Owner.Root=*Q.Root;
    Owner.Folder=*Dir;
    Status=Journal::Claim(Owner,Q.Candidate,Q.Generation,Q.Id,Q.Project);
    if (Status!=Result::Ok) return Status;
    if ((Owner.Header.Kind==3)!=Q.History) return Result::Identity;
    FStage Source,Second,Copy,Output,OriginalStage,Final;
    Source.Adopt(Owner);
    const bool PartSource=Q.Files.Contains(Part);
    const FString CopyName=Stem(Q)+TEXT(".bin");
    FString Stage,Utc;
    if (!Names(Q,Stage,Utc)) return Result::Identity;
    auto Pin=[&](FStage& File,const FString& Leaf){
        if (const auto* Id=Q.Files.Find(Leaf)) Status=File.Acquire(Name(Leaf),Id);
        return Status==Result::Ok;
    };
    if ((PartSource && !Pin(Second,DataName)) || !Pin(Final,Manifest) || !Pin(OriginalStage,WriterStage) ||
        !Pin(Copy,CopyName) || !Pin(Output,Stage)) return Status;
    Storage::Inventory Current;
    Status=Storage::List(Owner.Folder,Current,Q.History);
    if (Status!=Result::Ok) return Status;
    if (!Current.OrderIndependentCompareEqual(Q.Files)) return Result::Identity;

    // Keep the expected inventory in step only with successful operations on our
    // pinned files. Never adopt an entry first seen during replay or a retry.
    auto Stable=[&](const TCHAR* Phase){
#if PW_TEST_HOST
        if (Q.BeforeCheck) Q.BeforeCheck(Phase);
#endif
        Storage::Inventory Actual;
        Storage::FileId Parent;
        return !Cancel && Parent.Inspect(Owner.Folder,true)==Result::Ok && Parent==Q.Candidate.Parent &&
            Storage::List(Owner.Folder,Actual,Q.History)==Result::Ok && Actual.OrderIndependentCompareEqual(Current);
    };
    // A busy operation may follow one of our own renames. Carry forward only
    // identities we just pinned, then revalidate the whole set on retry.
    auto Changed=[&](){
        if (!Retry) return;
        Retry->Files=Current;
        const auto* First=Current.Find(Part);
        const auto* Other=Current.Find(DataName);
        Retry->Candidate.DataName=First ? Storage::Blocks::Part : Other ? Storage::Blocks::Final : Storage::Blocks::None;
        if (First || Other) Retry->Candidate.Source=First ? *First : *Other;
    };
    auto Create=[&](FStage& File,const FString& Leaf){
        auto Code=File.Acquire(Name(Leaf),nullptr);
        if (Code==Result::Ok) Code=File.Identify(Current.Add(Leaf));
        if (Code==Result::Ok) Changed();
        return Code;
    };
    auto Move=[&](FStage& File,const FString& From,const FString& To,int64 Size){
        if (!Stable(TEXT("move"))) return Result::Conflict;
        auto Code=File.Move(Name(To),Size);
        if (Code==Result::Ok)
        {
            Current.Remove(From);
            Code=File.Identify(Current.Add(To));
            if (Code==Result::Ok) Changed();
        }
        return Code;
    };
    auto Discard=[&](FStage& File,const FString& Leaf){
        if (!File.Open()) return Result::Ok;
        if (!Stable(TEXT("cleanup"))) return Result::Conflict;
        const auto Code=File.Discard();
        if (Code==Result::Ok) { Current.Remove(Leaf); Changed(); }
        return Code;
    };
    auto Retire=[&](){
        return Stable(TEXT("retire")) ? Owner.Retire() : Result::Conflict;
    };
    if (Q.History)
    {
        if (PartSource || OriginalStage.Open() || (Source.Open() && Copy.Open()) ||
            (Final.Open() && (!Source.Open() || Output.Open()))) return Result::Conflict;
        TMap<FString,TSharedPtr<FStage>> Slots;
        for (const auto& Pair:Q.Files)
            if (HistorySlot(Q,Pair.Key))
            {
                auto File=MakeShared<FStage>();
                if (!Pin(*File,Pair.Key)) return Status;
                Slots.Add(Pair.Key,File);
            }
        auto Interrupted=[&](const TCHAR* Point){
#if PW_TEST_HOST
            if (Q.Stop==Point) return true;
#endif
            return Cancel.load();
        };
        auto Cleanup=[&]{
            for (auto& Pair:Slots)
            {
                const auto Code=Discard(*Pair.Value,Pair.Key);
                if (Code!=Result::Ok) return Code;
                if (Interrupted(TEXT("slot"))) return Result::Busy;
            }
            return Retire();
        };
        Recent::FDisk Disk;
        auto& Control=Disk.Control;
#if PW_TEST_HOST
        Disk.Fault=Q.Stop;
#endif
        Status=Disk.Load(Owner);
        if (Status!=Result::Ok && Status!=Result::Identity) return Status;
        const bool Known=Status==Result::Ok;
        // A choice binds only once something was made from it. Until then a damaged slot only changes the choice.
        const bool Made=Final.Open() || Source.Open() || Output.Open() || Copy.Open();
        bool Frozen=Known && Control.Ticks && Made;
#if PW_TEST_HOST
        if (Q.Stop==TEXT("old_rule")) Frozen=Known && Control.Ticks;
#endif
        const auto Stored=Control;
        if (Made && !Frozen) return Result::Conflict;
        if (!Known || Control.Revoked || Control.Discarding)
        {
            if (Made) return Result::Conflict;
            Out.State=EState::Unproven;
            Out.Revoked=Known && Control.Revoked;
            if (Q.Action==EAction::Inspect) return Result::Ok;
            if (Q.Action!=EAction::Discard) return Result::Identity;
            Status=Cleanup();
            if (Status==Result::Ok) Out.State=EState::Discarded;
            return Status;
        }
        auto Exact=[&](FStage& File,int32 Size,uint32 Crc){
            if (Size<=0 || Size>Storage::HistoryLimit) return false;
            File.Named=true;
            return File.Verify(Size,FString::Printf(TEXT("%08x"),Crc));
        };
        if (Final.Open())
        {
            if (!Exact(Source,Control.Data,Control.DataCrc) || !Exact(Final,Control.Manifest,Control.ManifestCrc))
                return Result::Conflict;
            Out.State=EState::Published;
            if (Q.Action==EAction::Inspect) return Result::Ok;
            return Q.Action==EAction::Finish ? Cleanup() : Result::Conflict;
        }

        FBytes Empty,Bytes,Json;
        FMemoryReader Opening(Disk.Opening),None(Empty);
        auto Header=Journal::Replay(Opening,None,Q.Id,Q.Project).Header;
        if (!Header || !Stamp(Field(Header,TEXT("captured_utc")))) return Result::Identity;
        Out.Captured=Field(Header,TEXT("captured_utc"));
        // Walk only the committed table. A spare or a previous rotation has
        // no vote. A hole ends a run even if both timestamps happen to match.
        TArray<Journal::FSegment> Run;
        FReplay Selected;
        int64 First=0,Last=0;
        bool Damaged=false,Missing=false;
        bool Found=false,Refused=false;
        auto Choose=[&]{
            if (Run.IsEmpty()) return Result::Ok;
            Selected=FReplay{};
            Bytes.Reset();
#if PW_TEST_HOST
            Refused=Q.Stop==TEXT("assembly_error");
#endif
            // This works on verified bytes in memory. A refusal is no disk error, and no reason to offer older history.
            Refused=Refused || !Journal::Assemble(Header,Run,Selected,Bytes,Cancel);
            if (Cancel) return Result::Busy;
            if (Refused) Bytes.Reset();
            else Found=Selected.Playable();
            return Result::Ok;
        };
        for (int32 I=Disk.Table.Count-1; I>=0; --I)
        {
            if (Cancel) return Result::Busy;
            const auto& E=Disk.Table.Items[I];
            if (E.From<Control.Floor || (Frozen && (E.Ordinal<Control.First || E.Ordinal>Control.Last))) continue;
            const auto* File=Slots.Find(Recent::FDisk::Leaf(Q.Generation,E.Slot));
            Journal::FSegment Segment;
            auto Check=File ? Disk.Read(**File,E,Segment) : Result::Identity;
#if PW_TEST_HOST
            if (Q.Stop==TEXT("read_error")) Check=Result::IO;
#endif
            if (Check!=Result::Identity && Check!=Result::Ok) return Check;
            const bool Valid=Check==Result::Ok;
            if (!Valid) Damaged=true;
            if (!Valid || (First && (E.Ordinal+1!=First || E.To!=Run[0].From)))
            {
                if (Frozen) return Result::Conflict;
                Missing=First!=0;
                if ((Status=Choose())!=Result::Ok) return Status;
                if (Found || Refused) break;
                Missing=false;
                Run.Reset();
                First=Last=0;
                if (!Valid) continue;
            }
            if (!First) Last=E.Ordinal;
            First=E.Ordinal;
            Run.Insert(MoveTemp(Segment),0);
        }
        if (!Found && !Refused && (Status=Choose())!=Result::Ok) return Status;
        if (Cancel) return Result::Busy;
        if (Frozen && (!Found || First!=Control.First || Last!=Control.Last)) return Result::Conflict;
        if (Found)
        {
            Selected.MissingStart=Frozen ? Control.MissingStart!=0 : Missing || (Control.Gap && Control.Gap+1==First);
            Selected.Result=(Frozen ? Control.Damage!=0 : Damaged) ? EResult::Damaged :
                Control.Gap>Last ? EResult::Uncommitted : EResult::Prefix;
            if (Selected.Result==EResult::Damaged) Selected.Damage=TEXT("checksum");
            Out.Replayed=Selected.Result;
            Out.Damage=Selected.Damage;
            Out.Through=Selected.Ends.Last();
            Out.Drops=int64(Selected.State->GetNumberField(TEXT("drops")));
            const int64 Ticks=Control.Ticks ? Control.Ticks : FDateTime::UtcNow().GetTicks();
            const auto Leaf=Stem(Q)+FString::Printf(TEXT("-%lld.json"),Ticks);
            if (Output.Open() && Leaf!=Stage) return Result::Conflict;
            Stage=Leaf;
            if (!Recovered(Selected,FDateTime(Ticks).ToIso8601(),Json)) return Result::Identity;
            const auto DataSum=FCrc::MemCrc32(Bytes.GetData(),Bytes.Num());
            const auto JsonSum=FCrc::MemCrc32(Json.GetData(),Json.Num());
            if (Frozen && (Control.Data!=Bytes.Num() || Control.Manifest!=Json.Num() ||
                Control.DataCrc!=DataSum || Control.ManifestCrc!=JsonSum)) return Result::Conflict;
            Control.First=First;
            Control.Last=Last;
            Control.Damage=Selected.Result==EResult::Damaged;
            Control.MissingStart=Selected.MissingStart;
            Control.Ticks=Ticks;
            Control.Data=Bytes.Num();
            Control.Manifest=Json.Num();
            Control.DataCrc=DataSum;
            Control.ManifestCrc=JsonSum;
        }
        auto Matches=[](FStage& File,const FBytes& Expected,bool Partial){
            if (!File.Open()) return true;
            const auto Size=File.Length();
            if (Size<0 || Size>Expected.Num() || (!Partial && Size!=Expected.Num())) return false;
            FBytes Existing;
            Existing.SetNumUninitialized(Size);
            return !Size || (File.Read(0,Existing.GetData(),Size) &&
                !FMemory::Memcmp(Existing.GetData(),Expected.GetData(),Size));
        };
        if (!Matches(Source,Bytes,false) || !Matches(Copy,Bytes,true) || !Matches(Output,Json,true)) return Result::Conflict;
        Out.State=Found ? EState::Recoverable : Refused ? EState::Unproven : EState::DiscardOnly;
        Out.Required=(Source.Open() ? 0 : Bytes.Num())+Json.Num();
        if (Q.Action==EAction::Inspect) return Result::Ok;
        if (Q.Action==EAction::Discard)
        {
            if ((Status=Discard(Copy,CopyName))!=Result::Ok || (Status=Discard(Output,Stage))!=Result::Ok ||
                (Status=Discard(Source,DataName))!=Result::Ok) return Status;
            // Until here all inputs still exist. From here an interrupted discard
            // must never try to replay a now incomplete frozen selection.
            Control.Discarding=1;
            if (!Stable(TEXT("discard")) || !Disk.Freeze()) return Result::IO;
            Status=Cleanup();
            if (Status==Result::Ok) Out.State=EState::Discarded;
            return Status;
        }
        if (!Found || Q.Action!=EAction::Recover) return Result::Conflict;
        int64 JournalBytes=Storage::JournalSize(Owner);
#if PW_TEST_HOST
        if (Q.Stop==TEXT("size_error")) JournalBytes=-1;
#endif
        if (JournalBytes<0) return Result::IO;
        if (!Stable(TEXT("freeze")) || (FMemory::Memcmp(&Stored,&Control,sizeof(Control)) && !Disk.Freeze())) return Result::IO;
        if (Interrupted(TEXT("freeze"))) return Result::Busy;
        if ((Status=Discard(Copy,CopyName))!=Result::Ok || (Status=Discard(Output,Stage))!=Result::Ok) return Status;
        Owner.Data=nullptr; // Source and every still-pinned slot are charged as foreign.
        Status=Owner.Grow(JournalBytes+Out.Required,Storage::StoreLimit);
        if (Status==Result::Quota)
        {
            Storage::Guard Lock(Owner.Root);
            Storage::Totals Sum;
            Sum.Files[0]=Owner.File;
            Out.HistoryFull=Lock.Locked && Storage::Scan(Owner.Root,Owner.Folder,Sum)==Result::Ok &&
                Storage::HistoryLimit-Sum.Safety<Storage::StoreLimit-Sum.Actual-Sum.Held;
        }
        if (Status!=Result::Ok) return Status;
        auto Publish=[&](FStage& File,const FString& Temp,const FString& To,const FBytes& Raw){
            if (!Stable(TEXT("create"))) return Result::Conflict;
            auto Code=Create(File,Temp);
            if (Code!=Result::Ok) return Code;
            if (!File.Write(Raw.GetData(),Raw.Num()) || !File.Flush() ||
                !File.Reopen(Name(Temp),Raw.Num()) || !Matches(File,Raw,false)) return Result::IO;
            if (Interrupted(*To)) return Result::Busy;
            Code=Move(File,Temp,To,Raw.Num());
            if (Code!=Result::Ok) return Code;
            return File.Reopen(Name(To),Raw.Num()) && Matches(File,Raw,false) ? Result::Ok : Result::IO;
        };
        if (!Source.Open() && (Status=Publish(Copy,CopyName,DataName,Bytes))!=Result::Ok) return Status;
        if ((Status=Publish(Output,Stage,Manifest,Json))!=Result::Ok) return Status;
        if (Interrupted(TEXT("published"))) return Result::Busy;
        Out.State=EState::Published;
        return Cleanup();
    }
    FInput Stream(Owner,nullptr,Cancel),Data(Owner,&Source,Cancel);
    const auto R=Journal::Replay(Stream,Data,Q.Id,Q.Project);
    if (Cancel) return Result::Busy;
    if (R.Result==EResult::IO) return Result::IO;
    if (!R.Header || R.Result==EResult::Foreign || R.Result==EResult::Unsupported || R.Result==EResult::Limit ||
        !Stamp(Field(R.Header,TEXT("captured_utc")))) return Result::Identity;
    // The claim has shown that the journal and its folder are ours. Data of which it proves nothing may only be
    // discarded, and only while nothing else lies beside it but a manifest which the writer staged.
    const bool Unproven=Source.Open() && !R.Bytes;
    if (Unproven && (R.Result==EResult::Final || Final.Open() || Output.Open() || Copy.Open() || Second.Open()))
        return Result::Identity;
    Out.Captured=Field(R.Header,TEXT("captured_utc"));
    Out.Through=R.Ends.IsEmpty() ? 0 : R.Ends.Last();
    Out.Press=R.Press;
    Out.Replayed=R.Result;
    Out.Damage=R.Result==EResult::Damaged ? R.Damage : FString();
    double Drops=0;
    if (R.State && R.State->TryGetNumberField(TEXT("drops"),Drops)) Out.Drops=int64(Drops);
    auto Stop=[&](const TCHAR* Point){
#if PW_TEST_HOST
        if (Q.Stop==Point) return true;
#endif
        return Cancel.load();
    };
    if (Second.Open() && !Match(Source,Second,R.Bytes,Cancel)) return Result::Conflict;
    const bool Published=Final.Open();
    // The writer stages its manifest and then writes the final frame, which alone vouches for it. Without the frame
    // the file says nothing, and both actions remove it.
    const bool Abandoned=OriginalStage.Open() && !Published && !R.Final;
    const bool OriginalReady=OriginalStage.Open() && !Abandoned;
    const bool Cut=R.Bytes<Data.TotalSize();
    if ((Published && (OriginalReady || Output.Open() || Copy.Open() || (PartSource && !Second.Open()) ||
        (!PartSource && Cut))) || (OriginalStage.Open() && (Copy.Open() || Output.Open() || PartSource)) ||
        (Copy.Open() && (!PartSource || Second.Open() || !Cut || Copy.Length()<0 || Copy.Length()>R.Bytes ||
        !Match(Source,Copy,Copy.Length(),Cancel)))) return Result::Conflict;

    FBytes Raw,Existing;
    if (Published || OriginalReady)
    {
        if (!Load(Published ? Final : OriginalStage,Existing)) return Result::IO;
        if (Original(R,Existing,Published))
        {
            // A normal publication never produces a second data name.
            if (PartSource) return Result::Conflict;
            Raw=Existing;
        }
        else
        {
            FData M;
            if (!Published || !R.Playable() || !Journal::Decode(Existing,M) ||
                !Stamp(Field(M,TEXT("recovered_utc"))) ||
                !Recovered(R,Field(M,TEXT("recovered_utc")),Raw,PartSource ? FData() : M) ||
                Raw!=Existing) return Result::Conflict;
        }
    }
    else if (R.Playable())
    {
        if (Stage.IsEmpty())
        {
            const auto Time=FDateTime::UtcNow();
            Utc=Time.ToIso8601();
            Stage=Stem(Q)+FString::Printf(TEXT("-%lld.json"),Time.GetTicks());
        }
        if (!Recovered(R,Utc,Raw)) return Result::IO;
        if (Output.Open() && (!Load(Output,Existing) || Existing.Num()>Raw.Num() ||
            (Existing.Num() && FMemory::Memcmp(Existing.GetData(),Raw.GetData(),Existing.Num())))) return Result::Conflict;
    }
    else if (Output.Open() || Copy.Open() || Second.Open()) return Result::Conflict;
    Out.State=Published ? EState::Published : OriginalReady ? EState::Finishable :
        R.Playable() ? EState::Recoverable : Unproven && Data.TotalSize() ? EState::Unproven : EState::DiscardOnly;
    // Only what recovery adds needs room. The store's scan already charges the files which are there.
    const bool NeedCopy=!Published && Cut && !Second.Open();
    const int64 MoreData=NeedCopy ? R.Bytes-(Copy.Open() ? Copy.Length() : 0) : 0;
    const int64 MoreJson=Published || OriginalReady || !R.Playable() ? 0 : Raw.Num()-Existing.Num();
    Out.Required=MoreData+MoreJson;
    if (Q.Action==EAction::Inspect) return Result::Ok;
    if (Cancel) return Result::Busy;
    if (Q.Action==EAction::Discard)
    {
        if (Published) return Result::Conflict;
        Status=Discard(Output,Stage);
        if (Status==Result::Ok) Status=Discard(Copy,CopyName);
        if (Status==Result::Ok) Status=Discard(OriginalStage,WriterStage);
        if (Status==Result::Ok) Status=Discard(Second,DataName);
        if (Status==Result::Ok) Status=Discard(Source,PartSource ? Part : DataName);
        if (Status==Result::Ok) Status=Retire();
        if (Status==Result::Ok) Out.State=EState::Discarded;
        return Status;
    }
    FStage* Blocks=Second.Open() ? &Second : &Source;
    FStage* Index=Published ? &Final : OriginalReady ? &OriginalStage : &Output;
    if (!Published)
    {
        if (!R.Playable() || (Q.Action==EAction::Finish)!=OriginalReady) return Result::Conflict;
        const int64 Need=Stream.TotalSize()+Data.TotalSize()+MoreData+MoreJson;
        int64 Free=-1;
#if PW_TEST_HOST
        Free=Q.Free;
#endif
        Status=Owner.Grow(Need,Storage::StoreLimit,Free);
        if (Status!=Result::Ok) return Status;
        // First of all, so that it never lies beside a file of this recovery.
        if (Abandoned)
        {
            Status=Discard(OriginalStage,WriterStage);
            if (Status!=Result::Ok) return Status;
            if (Stop(TEXT("unstaged"))) return Result::Busy;
        }
        if (NeedCopy)
        {
            if (!PartSource)
            {
                Status=Move(Source,DataName,Part,Data.TotalSize());
                if (Status!=Result::Ok) return Status;
                if (Stop(TEXT("preserve"))) return Result::Busy;
            }
            if (Copy.Open() && Copy.Length()!=R.Bytes)
            {
                Status=Discard(Copy,CopyName);
                if (Status!=Result::Ok) return Status;
            }
            if (!Copy.Open())
            {
                Status=Create(Copy,CopyName);
                if (Status!=Result::Ok) return Status;
                uint8 Buffer[16384];
                for (int64 At=0; At<R.Bytes;)
                {
                    if (Cancel) return Result::Busy;
                    int32 N=int32(FMath::Min<int64>(sizeof(Buffer),R.Bytes-At));
                    if (!At && Stop(TEXT("copy"))) N=1;
                    if (!Source.Read(At,Buffer,N) || !Copy.Write(Buffer,N)) return Result::IO;
                    if (Stop(TEXT("copy"))) return Result::Busy;
                    At+=N;
                }
                if (!Copy.Flush()) return Result::IO;
            }
            if (!Copy.Reopen(Name(CopyName),R.Bytes) || !Match(Source,Copy,R.Bytes,Cancel)) return Result::Conflict;
            Blocks=&Copy;
        }
        if (NeedCopy || (PartSource && !Second.Open()))
        {
            Status=Move(*Blocks,NeedCopy ? CopyName : FString(Part),DataName,R.Bytes);
            if (Status!=Result::Ok) return Status;
            if (Stop(TEXT("blocks"))) return Result::Busy;
        }
        if (!OriginalReady)
        {
            if (Output.Open() && Existing!=Raw)
            {
                Status=Discard(Output,Stage);
                if (Status!=Result::Ok) return Status;
            }
            if (!Output.Open())
            {
                Status=Create(Output,Stage);
                if (Status!=Result::Ok) return Status;
                if (!Output.Write(Raw.GetData(),Stop(TEXT("json")) ? 1 : Raw.Num())) return Result::IO;
                if (Stop(TEXT("json"))) return Result::Busy;
                if (!Output.Flush()) return Result::IO;
            }
        }
        FBytes Check;
        if (!Index->Reopen(Name(OriginalReady ? FString(WriterStage) : Stage),Raw.Num()) ||
            !Load(*Index,Check) || Check!=Raw || !Blocks->Reopen(Name(DataName),R.Bytes)) return Result::Conflict;
        if (Stop(TEXT("ready"))) return Result::Busy;
        Status=Move(*Index,OriginalReady ? FString(WriterStage) : Stage,Manifest,Raw.Num());
        if (Status!=Result::Ok) return Status;
        if (Stop(TEXT("published"))) return Result::Busy;
    }
    FBytes Verified;
    if (!Index->Reopen(Name(Manifest),Raw.Num()) || !Load(*Index,Verified) || Verified!=Raw ||
        !Blocks->Reopen(Name(DataName),R.Bytes) ||
        (Blocks!=&Source && !Match(Source,*Blocks,R.Bytes,Cancel))) return Result::Conflict;
    Out.State=EState::Published;
    if (Cancel) return Result::Busy;
    if (Blocks!=&Source)
    {
        Status=Discard(Source,Part);
        if (Status!=Result::Ok) return Status;
        if (Stop(TEXT("cleaned"))) return Result::Busy;
    }
    return Retire();
}

FOutcome Apply(const FRequest& Q,const std::atomic<bool>& Cancel)
{
    FOutcome Out;
    Out.Status=Run(Q,Cancel,Out);
    return Out;
}

bool FWorker::Start(FRequest Request)
{
    if (Pending.IsValid()) return false;
    Cancel=false;
    Pending=Async(EAsyncExecution::ThreadPool,[this,Q=MoveTemp(Request)]() mutable {
        const double End=FPlatformTime::Seconds()+3;
        float Delay=.025f;
        for (;;)
        {
            FOutcome Out;
            FRequest Next=Q;
            Out.Status=Run(Q,Cancel,Out,&Next);
            Q=MoveTemp(Next);
            if (Cancel || Out.Status!=Result::Busy || FPlatformTime::Seconds()+Delay>=End) return Out;
            FPlatformProcess::Sleep(Delay);
            if (Cancel || FPlatformTime::Seconds()>=End) return Out;
            Delay=FMath::Min(.4f,Delay*2);
        }
    });
    return true;
}

bool FWorker::Poll(FOutcome& Out)
{
    if (!Pending.IsValid() || !Pending.IsReady()) return false;
    Out=Pending.Get();
    Pending=TFuture<FOutcome>();
    return true;
}

void FWorker::Shutdown()
{
    Cancel=true;
    if (Pending.IsValid()) { Pending.Wait(); Pending=TFuture<FOutcome>(); }
}

TArray<FFound> Discover(const FString& Root,const FString& Project,const std::atomic<bool>& Cancel)
{
    TArray<FFound> Out;
    const FString Base=Native(Root);
    if (!Storage::Plain(*Base) || !Storage::Plain(*Native(FPaths::GetPath(Base)))) return Out;
    TArray<FString> Folders;
    IFileManager::Get().FindFiles(Folders,*(Base/TEXT("*")),false,true);
    Folders.Sort();
    for (const auto& Id:Folders)
    {
        if (Cancel || Out.Num()>=MaxFound) break;
        if (Id.Len()!=16 || !Algo::AllOf(Id,[](TCHAR Ch){return FChar::IsHexDigit(Ch);}) ||
            Storage::Missing(*Native(Base/Id/TEXT("journal.bin")))) continue;
        FGuid Generation;
        FData Header;
        if (Journal::Peek(Base,Id,Project,Generation,Header)!=Result::Ok) continue;
        const FString Captured=Field(Header,TEXT("captured_utc"));
        if (Stamp(Captured)) Out.Add({Id,Captured,Generation,Header->HasField(TEXT("save")),Header->HasField(TEXT("history_version"))});
    }
    Out.Sort([](const FFound& A,const FFound& B){
        return A.Captured==B.Captured ? A.Id<B.Id : A.Captured>B.Captured;
    });
    return Out;
}

bool FItem::Offers(EAction Action) const
{
    if (!Checked) return false;
    switch (Outcome.State)
    {
    case EState::Recoverable: return Action==EAction::Recover || Action==EAction::Discard;
    case EState::Finishable: return Action==EAction::Finish || Action==EAction::Discard;
    case EState::Published: return Action==EAction::Finish;
    case EState::DiscardOnly: case EState::Unproven: return Action==EAction::Discard;
    default: return false;
    }
}

static FString Megabytes(int64 Bytes)
{
    return FString::Printf(TEXT("%.1f MB"),FMath::Max(.1,Bytes/1048576.));
}

// Why nothing, or not everything, happened. A choice may have removed or moved files before it stopped, so only a
// check says that nothing changed.
static FString Why(const FOutcome& Out,EAction Action)
{
    const FString Then=Action==EAction::Inspect ? TEXT(" Nothing was removed.") : TEXT(" Check it again.");
    switch (Out.Status)
    {
    case Result::Busy: return TEXT("Something else is using these files. Try again in a moment.");
    case Result::Quota:
        if (Out.HistoryFull) return TEXT("The 32 MiB for recent history on disk are full. Discard another interrupted recent history and try again.");
        return TEXT("Clip storage is full. Remove saved clips and try again.");
    case Result::Space: return TEXT("The disk has too little free space. It needs about ")+Megabytes(Out.Required)+TEXT(" more.");
    case Result::Unknown: return TEXT("Clip storage could not be measured.")+Then;
    case Result::Permission: return TEXT("Access to these files was refused.");
    case Result::Conflict: return TEXT("The files disagree with each other or changed.")+Then;
    case Result::IO: return TEXT("Reading or writing failed. Check the disk and try again.");
    default: return TEXT("This is not a recording which can be verified as it stands.")+Then;
    }
}

FString FItem::Describe() const
{
    if (!Checked) return TEXT("Not checked. Check reads the recording and changes none of its recorded data.");
    FString Text;
    switch (Outcome.State)
    {
    case EState::Recoverable:
        Text=FString::Printf(TEXT("Verified through %.1f s. Recover publishes this part as a private clip."),Outcome.Through/1.e6);
        break;
    case EState::Finishable:
        Text=FString::Printf(TEXT("The save is complete, %.1f s. Finish publishes it as a private clip."),Outcome.Through/1.e6);
        break;
    case EState::Published: return TEXT("Already published as a clip. Finish cleanup removes its leftover work files.");
    case EState::DiscardOnly: return TEXT("No playable data was recorded. It can only be discarded.");
    case EState::Unproven:
        if (Outcome.Revoked) return TEXT("This history was turned off or no longer needed, but not all of its files could be deleted. It can only be discarded.");
        return TEXT("Its data could not be verified and cannot be recovered. It can only be discarded.");
    default: return TEXT("This recording cannot be verified. Nothing was changed.");
    }
    if (Outcome.Press==EPress::Verified) Text+=TEXT("\nThe save key press is inside the verified part.");
    else if (Outcome.Press==EPress::BeforePress) Text+=TEXT("\nThe verified data ends before the save key press.");
    else if (Outcome.Press==EPress::Unverified) Text+=TEXT("\nWhether the data reaches the save key press is unknown.");
    else if (Outcome.Press==EPress::PostPlay) Text+=TEXT("\nSaved after play had ended.");
    if (Outcome.Replayed==EResult::Damaged)
        Text+=History ? TEXT("\nDamaged history was excluded. Only one continuous interval is verified.") : TEXT("\nA damaged part (")+Outcome.Damage+TEXT(") and everything after it are left out.");
    else if (Outcome.Replayed==EResult::Torn || Outcome.Replayed==EResult::Uncommitted ||
        Outcome.Replayed==EResult::BadJournal) Text+=TEXT("\nAn unfinished last part is left out.");
    if (Outcome.Drops) Text+=FString::Printf(TEXT("\n%lld observations were lost while recording."),Outcome.Drops);
    if (Outcome.Required) Text+=TEXT("\nNeeds up to ")+Megabytes(Outcome.Required)+TEXT(" more clip storage while it works.");
    return Text;
}

static const TCHAR* Stale=TEXT("  Saved clips changed since the check. Check it again.");

FItem* FReview::Find(const FString& Id)
{
    return Items.FindByPredicate([&](const FItem& Item){return Item.Id==Id;});
}

bool FReview::Start(FItem& Item,EAction Action)
{
    FRequest Q;
    if (Action==EAction::Inspect)
    {
        Q.Root=Root;
        Q.Id=Item.Id;
        Q.Project=Project;
        Q.Generation=Item.Generation;
        Q.History=Item.History;
        const auto Status=Snapshot(Q);
        if (Status!=Result::Ok)
        {
            Item.Checked=false;
            Item.Outcome=FOutcome();
            Item.Outcome.Status=Status;
            Message=Item.Id+TEXT("  ")+Why(Item.Outcome,Action);
            ++Changes;
            return false;
        }
        Item.Request=Q;
    }
    else Q=Item.Request;
    Q.Action=Action;
#if PW_TEST_HOST
    if (Prepare) Prepare(Q);
#endif
    if (!Worker.Start(MoveTemp(Q))) return false;
    Active=Item.Id;
    Doing=Action;
    Overlapped=Scan.IsValid();
    Message.Reset();
    ++Changes;
    return true;
}

bool FReview::Check(const FString& Id,uint64 Revision)
{
    auto* Item=Find(Id);
    if (Closed || Busy() || !Item) return false;
    Item->Checked=false;
    Item->Revision=Revision;
    return Start(*Item,EAction::Inspect);
}

bool FReview::Act(const FString& Id,EAction Action,uint64 Revision)
{
    auto* Item=Find(Id);
    if (Closed || Busy() || !Item || Action==EAction::Inspect) return false;
    if (Item->Revision!=Revision || !Item->Offers(Action))
    {
        Item->Checked=false;
        Message=Id+Stale;
        ++Changes;
        return false;
    }
    return Start(*Item,Action);
}

void FReview::Merge(const TArray<FFound>& Found)
{
    TArray<FItem> Next;
    for (const auto& Entry:Found)
    {
        auto* Old=Find(Entry.Id);
        if (Old && Old->Generation==Entry.Generation) Next.Add(*Old);
        else static_cast<FFound&>(Next.AddDefaulted_GetRef())=Entry;
    }
    Items=MoveTemp(Next);
}

bool FReview::Pump(uint64 Revision)
{
    if (Closed) return false;
    bool Ran=false;
    FOutcome Out;
    if (Worker.Poll(Out))
    {
        const FString Id=Active;
        Active.Reset();
        const bool Ok=Out.Status==Result::Ok;
        if (auto* Item=Find(Id))
        {
            Item->Outcome=Out;
            Item->Checked=false;
            if (Doing==EAction::Inspect)
            {
                Item->Checked=Ok && Item->Revision==Revision;
                if (!Ok) Message=Id+TEXT("  ")+Why(Out,Doing);
                else if (!Item->Checked) Message=Id+Stale;
            }
        }
        if (Doing!=EAction::Inspect)
        {
            Ran=true;
            ++Actions;
            Wanted=true;
            Message=Id+TEXT("  ");
            if (!Ok) Message+=(Out.State==EState::Published ? TEXT("Published, but its work files remain. ") : TEXT(""))+Why(Out,Doing);
            else
            {
                Message+=Doing==EAction::Discard ? TEXT("Discarded.") : TEXT("Published as a private clip under Saved clips.");
                Items.RemoveAll([&](const FItem& Item){return Item.Id==Id;});
            }
        }
        ++Changes;
    }
    for (auto& Item:Items)
        if (Item.Checked && Item.Revision!=Revision) { Item.Checked=false; ++Changes; }
    if (Scan.IsValid() && Scan.IsReady())
    {
        const auto Found=Scan.Get();
        Scan=TFuture<TArray<FFound>>();
        if (Overlapped) Wanted=true;
        else { Merge(Found); ++Changes; }
    }
    if (Wanted && !Scan.IsValid() && !Busy())
    {
        Wanted=Overlapped=false;
        Scan=Async(EAsyncExecution::ThreadPool,[this]{return Discover(Root,Project,Stop);});
    }
    return Ran;
}

void FReview::CancelWork()
{
    Closed=true;
    Wanted=false;
    Stop=true;
    Worker.CancelWork();
}

void FReview::Shutdown()
{
    CancelWork();
    Worker.Shutdown();
    if (Scan.IsValid()) { Scan.Wait(); Scan=TFuture<TArray<FFound>>(); }
}
}
